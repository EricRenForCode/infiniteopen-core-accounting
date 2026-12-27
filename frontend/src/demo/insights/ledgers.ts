import type { Account } from '@/types/account'
import type { Period } from '@/types/period'
import { DemoError, type DemoRequest, type DemoState } from '../contract'
import { balances, cents, money } from '../ledger'
import { getAccount, net, openingBalance, posted, reportPeriod, sum, validateRange } from './books'

type Params = DemoRequest['params']
const columns = [
  'opening_debit', 'opening_credit', 'current_debit', 'current_credit', 'closing_debit', 'closing_credit',
] as const

/** Sum individual balances once, then fold children into parents for display only. */
function trialBalance(state: DemoState, period: Period, params: Params) {
  const rows = balances(state, period.id)
  const summary = Object.fromEntries(columns.map(key => [`total_${key}`, money(sum(rows, r => cents(r[key])))]))
  const byId = new Map(rows.map(r => [r.account_id, r]))
  const accounts = [...state.accounts].sort((a, b) => a.code.localeCompare(b.code))
  type Row = Record<typeof columns[number], string> & { children: Row[] }
  const rollUp = ({ id, name, code, level, dc_type }: Account): Row[] => {
    const children = accounts.filter(a => a.parent_id === id).flatMap(rollUp)
    const own = byId.get(id)
    const fields = {} as Omit<Row, 'children'>
    for (const key of columns) {
      fields[key] = money(cents(own?.[key] ?? 0) + sum(children, r => cents(r[key])))
    }
    if (params.include_zero !== 'true' && columns.every(k => !cents(fields[k])) && !children.length) return []
    const sign = dc_type === 'D' ? 1 : -1
    const row = {
      ...fields, account_id: id, name, code, level,
      opening_balance: money(sign * (cents(fields.opening_debit) - cents(fields.opening_credit))),
      closing_balance: money(sign * (cents(fields.closing_debit) - cents(fields.closing_credit))),
      children: level >= Number(params.level) ? [] : children,
    }
    return [row]
  }
  return { period, summary, rows: accounts.filter(a => !a.parent_id).flatMap(rollUp) }
}

export function dashboard(state: DemoState, period: Period) {
  const counts = { draft: 0, submitted: 0, rejected: 0, audited: 0, posted: 0, reversed: 0, total: 0 }
  for (const v of state.vouchers) {
    if (v.period_id !== period.id) continue
    counts[v.status]++
    counts.total++
  }
  const rows = balances(state, period.id)
  const sample = state.vouchers.find(v => v.source === 'manual' && v.id.startsWith('seed-') && v.period_id === period.id
    && v.status === 'draft' && period.status === 'open')
  const debit = sum(rows, r => cents(r.current_debit))
  const credit = sum(rows, r => cents(r.current_credit))
  return {
    period, voucher_counts: counts,
    demo_draft: sample && {
      id: sample.id, summary: sample.entries[0].summary, amount: money(sum(sample.entries, e => cents(e.debit_amount))),
    },
    trial_balance: { total_debit: money(debit), total_credit: money(credit), is_balanced: debit === credit },
    recent_activity: [...state.vouchers].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 5).map(v => ({
      resource_type: 'voucher', resource_id: v.id, user: v.auditor_name || v.creator_name, created_at: v.updated_at,
      action: v.status === 'posted' ? 'post' : v.status === 'audited' ? 'audit' : v.status === 'reversed' ? 'reverse'
        : v.created_at === v.updated_at ? 'create' : 'update',
    })),
  }
}

function direction(value: number) {
  return value < 0 ? '贷' : value > 0 ? '借' : '平'
}

function movement(state: DemoState, period: Period, params: Params, account?: Account) {
  const { date_from: from, date_to: to } = params
  validateRange(from, to)
  // Both the general and detail views include all descendants of a selected parent.
  const scope = new Set(account ? [account.id] : [])
  if (account) {
    for (const a of [...state.accounts].sort((a, b) => a.level - b.level)) {
      if (a.parent_id && scope.has(a.parent_id)) scope.add(a.id)
    }
  }
  let opening = account ? sum(balances(state, period.id), r =>
    scope.has(r.account_id) ? cents(r.opening_debit) - cents(r.opening_credit) : 0) : 0
  let debit = 0
  let credit = 0
  const rows = []
  for (const { date, voucher_no, entries } of posted(state, period)) {
    if (to && date > to) continue
    for (const e of entries) {
      if (account && !scope.has(e.account_id)) continue
      if (from && date < from) {
        opening += net(e)
        continue
      }
      debit += cents(e.debit_amount)
      credit += cents(e.credit_amount)
      const item = getAccount(state, e.account_id)
      const balance = opening + debit - credit
      rows.push({
        date, voucher_no, account_code: item.code, account_name: item.name, summary: e.summary,
        debit: e.debit_amount, credit: e.credit_amount,
        balance: money(Math.abs(balance)), balance_direction: direction(balance),
      })
    }
  }
  if (!account) return { period, rows, total_debit: money(debit), total_credit: money(credit) }
  const closing = opening + debit - credit
  return {
    period, account, rows, current_debit: money(debit), current_credit: money(credit),
    opening_balance: money(Math.abs(opening)), opening_direction: direction(opening),
    closing_balance: money(Math.abs(closing)), closing_direction: direction(closing),
  }
}

function multiColumn(state: DemoState, period: Period, account: Account) {
  const names = new Map<string, string>()
  const rows = []
  for (const { date, voucher_no, entries } of posted(state, period)) {
    const own = entries.filter(e => e.account_id === account.id)
    if (!own.length) continue
    const column_values: Record<string, { debit: string; credit: string }> = Object.create(null)
    for (const e of entries) {
      if (e.account_id === account.id) continue
      const { code, name } = getAccount(state, e.account_id)
      names.set(code, name)
      const prev = column_values[code]
      column_values[code] = {
        debit: money(cents(prev?.debit ?? 0) + cents(e.debit_amount)),
        credit: money(cents(prev?.credit ?? 0) + cents(e.credit_amount)),
      }
    }
    rows.push({
      date, voucher_no, summary: own[0].summary, column_values,
      total_debit: money(sum(own, e => cents(e.debit_amount))),
      total_credit: money(sum(own, e => cents(e.credit_amount))),
    })
  }
  return {
    period, account, rows,
    columns: [...names.keys()].sort().map(code => ({ account_code: code, account_name: names.get(code) })),
    total_debit: money(sum(rows, row => cents(row.total_debit))),
    total_credit: money(sum(rows, row => cents(row.total_credit))),
  }
}

function quantityLedger(state: DemoState, period: Period, account: Account) {
  if (!account.is_quantity) throw new DemoError('请选择启用数量核算的科目')
  const opening = openingBalance(state, period, account.id)
  let priorAmount = 0
  let priorQty = 0
  let incomplete = false
  let amountIn = 0, amountOut = 0, qtyIn = 0, qtyOut = 0
  const rows = []
  const qty = (units: number) => (units / 10000).toFixed(4)
  for (const v of posted(state)) {
    if (v.period_id > period.id) continue
    for (const e of v.entries.filter(e => e.account_id === account.id)) {
      const units = Math.round(Number(e.quantity ?? 0) * 10000)
      const debit = cents(e.debit_amount), credit = cents(e.credit_amount)
      if (!units) incomplete = true
      if (v.period_id < period.id) {
        priorAmount += debit - credit
        priorQty += debit ? units : -units
        continue
      }
      qtyIn += debit ? units : 0
      qtyOut += credit ? units : 0
      amountIn += debit
      amountOut += credit
      const price = e.price || (units ? (100 * (debit + credit) / units).toFixed(4) : null)
      rows.push({
        date: v.date, voucher_no: v.voucher_no, summary: e.summary,
        quantity_in: qty(debit ? units : 0), quantity_out: qty(credit ? units : 0),
        amount_in: e.debit_amount, amount_out: e.credit_amount,
        unit_price_in: debit ? price : null, unit_price_out: credit ? price : null,
        quantity_balance: qty(priorQty + qtyIn - qtyOut), amount_balance: money(opening + amountIn - amountOut),
      })
    }
  }
  return {
    period, account, rows, unit: account.quantity_unit ?? '',
    quantity_warning: incomplete || priorAmount !== opening ? '缺少部分历史数量，结存数量仅供参考。' : null,
    opening_quantity: qty(priorQty), opening_amount: money(opening),
    total_quantity_in: qty(qtyIn), total_quantity_out: qty(qtyOut),
    total_amount_in: money(amountIn), total_amount_out: money(amountOut),
    closing_quantity: qty(priorQty + qtyIn - qtyOut), closing_amount: money(opening + amountIn - amountOut),
  }
}

export function ledgerReport(state: DemoState, { path, params }: DemoRequest) {
  const period = reportPeriod(state, params.period_id)
  switch (path) {
    case '/dashboard/summary': return dashboard(state, period)
    case '/reports/trial-balance': return trialBalance(state, period, params)
    case '/reports/journal': return movement(state, period, params)
    case '/reports/general-ledger': return movement(state, period, params, getAccount(state, params.account_id))
  }
  const match = /^\/reports\/(detail|multi-column|quantity)-ledger\/([^/]+)$/.exec(path)
  if (!match) return undefined
  const account = getAccount(state, match[2])
  if (match[1] === 'detail') return movement(state, period, params, account)
  if (match[1] === 'multi-column') return multiColumn(state, period, account)
  return quantityLedger(state, period, account)
}
