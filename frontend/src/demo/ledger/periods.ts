import type { AccountBalance, Period, PeriodCheck, PeriodCheckResponse } from '@/types/period'
import type { DemoRequest, DemoState } from '../contract'
import { balances, cents, money } from './balances'
import { ensure, find, openPeriod } from './common'
import { carryLines } from './entries'
import { demoUser, requirePermission } from './users'
import { nextNumber } from './vouchers'

const carry = {
  id: 'profit', name: '结转本期损益', description: '将收入和费用的剩余余额转入本年利润并记账。',
  rules: { required_on_close: true }, sort_order: 1, is_enabled: true,
}

function totals(rows: AccountBalance[], kind: 'opening' | 'current' | 'closing') {
  const dr = rows.reduce((n, row) => n + cents(row[`${kind}_debit`]), 0)
  const cr = rows.reduce((n, row) => n + cents(row[`${kind}_credit`]), 0)
  return { debit: money(dr), credit: money(cr), difference: money(Math.abs(dr - cr)) }
}

function trial(rows: AccountBalance[]) {
  const current = totals(rows, 'current')
  const pairs = { opening: totals(rows, 'opening'), current, closing: totals(rows, 'closing') }
  const invalid = Object.values(pairs).find(t => t.difference !== '0.00')
  const { debit, credit, difference } = invalid ?? current
  return { total_debit: debit, total_credit: credit, is_balanced: !invalid, difference, totals: pairs }
}

function openingView(state: DemoState, period: Period) {
  const rows = balances(state, period.id)
  const { debit, credit } = totals(rows, 'opening')
  const reason = period.status === 'closed' ? '会计期间已结账，无法录入期初余额'
    : period.id !== state.periods.at(-1)?.id ? '本期期初承接前期余额，仅账套首个期间可录入期初'
    : state.vouchers.some(v => v.period_id === period.id && v.posted_at) ? '本期已有记账记录，期初余额不可再修改' : ''
  return {
    period, editable: !reason, readonly_reason: reason, total_debit: debit, total_credit: credit,
    is_balanced: debit === credit,
    rows: rows.map(row => {
      const account = find(state.accounts, row.account_id, '科目')
      return { ...row, code: account.code, name: account.name, dc_type: account.dc_type,
        is_leaf: !state.accounts.some(a => a.parent_id === account.id) }
    }),
  }
}

function replaceOpening(state: DemoState, period: Period, input: { entries: AccountBalance[] }) {
  requirePermission(state, 'account:manage')
  const view = openingView(state, period)
  ensure(view.editable, view.readonly_reason, 409)
  const next: Record<string, number> = {}
  let diff = 0
  for (const row of input.entries) {
    const id = row.account_id
    ensure(find(state.accounts, id, '科目').is_enabled && view.rows.some(r => r.account_id === id && r.is_leaf),
      '期初只能录入已启用的末级科目')
    ensure(!Object.hasOwn(next, id), '期初科目重复')
    const debit = cents(row.opening_debit)
    const credit = cents(row.opening_credit)
    ensure(debit >= 0 && credit >= 0 && (!debit || !credit), '期初余额只能在一方填写非负金额')
    next[id] = debit - credit
    diff += next[id]
    money(diff)
  }
  ensure(!diff, '期初余额借贷不平衡')
  const result = openingView({ ...state, opening: next }, period)
  state.opening = next
  return result
}

interface Card {
  code: string
  name: string
  purchase_date: string
  purchase_amount: string
  salvage_value: string
  charges: Record<string, number>
  disposal_date?: string
}

function pendingAssets(state: DemoState, id: string) {
  const cards = state.extras.assetCards as Card[] | undefined
  if (!cards) return id >= '2026-06' ? ['设备折旧待核对'] : []
  return cards.filter(card => card.purchase_date.slice(0, 7) <= id &&
    (!card.disposal_date || card.disposal_date.slice(0, 7) > id) && !card.charges[id] &&
    cents(card.purchase_amount) - cents(card.salvage_value) > Object.entries(card.charges)
      .reduce((n, [month, charge]) => month < id ? n + charge : n, 0)
  ).map(card => card.code + ' ' + card.name)
}

function check(state: DemoState, id: string): PeriodCheckResponse {
  const period = find(state.periods, id, '会计期间')
  const unposted = state.vouchers.filter(v => v.period_id === id && !v.posted_at)
  const unaudited = unposted.filter(v => v.status !== 'audited')
  const rows = balances(state, id)
  const ok = trial(rows).is_balanced
  const reversed = rows.flatMap(row => {
    const account = find(state.accounts, row.account_id, '科目')
    return cents(account.dc_type === 'D' ? row.closing_credit : row.closing_debit)
      ? [account.code + ' ' + account.name] : []
  })
  const profit = carryLines(state, id, 'preview')
  const missing = pendingAssets(state, id)
  const order = period.status !== 'open' ? '期间已关闭' :
    state.periods.some(p => p.id < id && p.status === 'open') ? '请先完成前期结账' : ''
  const rowsForCheck: PeriodCheck[] = [
    { id: 1, name: '未记账凭证', status: unposted.length ? 'fail' : 'pass',
      detail: unposted.length + ' 条', items: unposted.map(v => v.voucher_no) },
    { id: 2, name: '未审核凭证', status: unaudited.length ? 'warn' : 'pass',
      detail: unaudited.length + ' 条', items: unaudited.map(v => v.voucher_no) },
    { id: 3, name: '折旧计提', status: missing.length ? 'warn' : 'pass',
      detail: missing.length ? missing.length + ' 项在用资产待计提' : '已核对本期折旧', items: missing },
    { id: 4, name: '试算平衡', status: ok ? 'pass' : 'fail', detail: ok ? '期初、发生额和期末借贷平衡' : '借贷不平衡' },
    { id: 5, name: '异常科目余额', status: reversed.length ? 'warn' : 'pass',
      detail: reversed.length + ' 个反向余额', items: reversed },
    { id: 6, name: '银行未达账', status: 'warn', detail: '请在银行对账页面复核未达账项' },
    { id: 7, name: '损益结转', status: profit.length ? 'fail' : 'pass',
      detail: profit.length ? '请先执行损益结转' : '损益科目无未结转余额' },
    { id: 8, name: '税金计提', status: 'warn', detail: '请核对本月税金计提情况' },
    { id: 9, name: '暂估清理', status: 'warn', detail: '请核对本月暂估、冲回记录' },
    { id: 10, name: '期间状态', status: order ? 'fail' : 'pass', detail: order || '期间已打开' },
  ]
  const summary = { pass: 0, fail: 0, warn: 0 }
  for (const item of rowsForCheck) summary[item.status]++
  return { period_id: id, checks: rowsForCheck, summary, can_close: !summary.fail }
}

function execute(state: DemoState, input: { period_id: string; template_ids: string[] }) {
  requirePermission(state, 'period:close')
  ensure(input.template_ids?.length === 1 && input.template_ids[0] === carry.id, '请选择损益结转模板')
  const period = openPeriod(state, input.period_id)
  const issue = check(state, period.id).checks.find(c => c.status === 'fail' && c.id !== 7)
  ensure(!issue, '暂不能结转，' + issue?.name + ' ' + issue?.detail, 409)
  const id = crypto.randomUUID()
  const entries = carryLines(state, period.id, id)
  if (!entries.length) return { executed: 0, details: [] }
  const now = new Date().toISOString()
  const actor = demoUser(state)
  const number = nextNumber(state, period.id, '结')
  state.vouchers.push({
    id, entries, voucher_no: number, status: 'posted', source: 'carry_forward',
    date: new Date(Date.UTC(period.year, period.month, 0)).toISOString().slice(0, 10),
    period_id: period.id, rejections: [], attachments: 0, creator_id: actor.id,
    creator_name: actor.display_name, auditor_id: actor.id, auditor_name: actor.display_name,
    created_at: now, updated_at: now, posted_at: now,
  })
  return { executed: 1, details: [{ template_id: carry.id, template_name: carry.name, voucher_no: number }] }
}

function addPeriod(state: DemoState, { year, month }: Pick<Period, 'year' | 'month'>) {
  ensure(Number.isInteger(year) && year >= 2000 && year <= 2100 &&
    Number.isInteger(month) && month >= 1 && month <= 12, '会计期间无效')
  const id = year + '-' + String(month).padStart(2, '0')
  ensure(!state.periods.some(p => p.id === id), '会计期间已存在', 409)
  ensure(!state.periods.some(p => p.id > id && p.status === 'closed'), '后续期间已结账，不能补建更早期间', 409)
  const period: Period = { id, year, month, status: 'open' }
  state.periods.push(period)
  state.periods.sort((a, b) => b.id.localeCompare(a.id))
  return period
}

export function periods(state: DemoState, { path, method, params, body }: DemoRequest) {
  if (path === '/periods' && method === 'GET') return { periods: state.periods, total: state.periods.length }
  if (path === '/periods' && method === 'POST') {
    requirePermission(state, 'period:close')
    return addPeriod(state, body as Period)
  }
  if (path === '/periods/current' && method === 'GET') return state.periods.findLast(p => p.status === 'open')
  if (path === '/carry-forward/templates' && method === 'GET') return [carry]
  if (path === '/carry-forward/check' && method === 'GET') return check(state, params.period_id)
  if (path === '/carry-forward/execute' && method === 'POST') {
    return execute(state, body as Parameters<typeof execute>[1])
  }
  const route = /^\/periods\/([^/]+)\/(trial-balance|opening-balances|close|reopen)$/.exec(path)
  if (!route) return
  const [, id, action] = route
  const period = find(state.periods, id, '会计期间')
  if (action === 'trial-balance' && method === 'GET') return trial(balances(state, id))
  if (action === 'opening-balances') {
    if (method === 'GET') return openingView(state, period)
    if (method === 'PUT') return replaceOpening(state, period, body as { entries: AccountBalance[] })
  }
  if (action === 'close' && method === 'POST') {
    requirePermission(state, 'period:close')
    const issue = check(state, id).checks.find(c => c.status === 'fail')
    ensure(!issue, '暂不能结账，' + issue?.name + ' ' + issue?.detail, 409)
    const nextId = new Date(Date.UTC(period.year, period.month, 1)).toISOString().slice(0, 7)
    if (!state.periods.some(p => p.id === nextId)) {
      addPeriod(state, { year: Number(nextId.slice(0, 4)), month: Number(nextId.slice(5)) })
    }
    period.status = 'closed'
    period.closed_at = new Date().toISOString()
    period.closed_by = demoUser(state).id
    return period
  }
  if (action === 'reopen' && method === 'POST') {
    requirePermission(state, 'period:reopen')
    ensure(period.status === 'closed', '仅可对已结账期间反结账', 409)
    ensure(!state.periods.some(p => p.id > id && p.status === 'closed') &&
      !state.vouchers.some(v => v.period_id > id && v.posted_at), '后续期间已有记账或结账记录', 409)
    period.status = 'open'
    delete period.closed_at
    delete period.closed_by
    return period
  }
}
