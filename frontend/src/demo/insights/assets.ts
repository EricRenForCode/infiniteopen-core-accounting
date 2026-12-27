import { periodDates, voucherDateError } from '@/lib/periodDates'
import type { FixedAsset } from '@/types/asset'
import type { Period } from '@/types/period'
import { DemoError, type DemoRequest, type DemoState } from '../contract'
import { cents, money } from '../ledger'
import { page } from '../ledger/common'
import { reportPeriod, sum } from './books'

type Card = Pick<FixedAsset,
  'id' | 'code' | 'name' | 'category' | 'purchase_date' | 'purchase_amount' | 'salvage_value'
  | 'depreciation_method' | 'useful_life_months' | 'dept_id' | 'created_at'
  | 'disposal_date' | 'disposal_amount' | 'disposal_period_id'
> & { charges: Record<string, number> }

// The sample ledger starts with ¥300,000 accumulated depreciation, then charges
// ¥20,000 in each of the five closed months. Keep every historical report reproducible.
function seedCards(): Card[] {
  const charges: Record<string, number> = {}
  for (let month = 0; month < 20; month++) {
    charges[new Date(Date.UTC(2024, 9 + month, 1)).toISOString().slice(0, 7)] = 2_000_000
  }
  return [{
    id: 'asset-warehouse', code: 'FA-001', name: '仓库自动分拣线', category: '生产设备',
    purchase_date: '2024-10-01', purchase_amount: '2400000.00', salvage_value: '0.00',
    depreciation_method: 'straight', useful_life_months: 120, dept_id: null, charges,
    created_at: '2024-10-01T00:00:00Z',
  }]
}

// Mirror asset_depreciation.monthly_charge: cap by the residual and clear the last rounding difference.
function monthly(card: Card, accumulated: number, elapsed: number) {
  const life = card.useful_life_months
  const original = cents(card.purchase_amount)
  const book = original - accumulated
  const basis = original - cents(card.salvage_value)
  const remaining = basis - accumulated
  const months = life - elapsed
  if (months < 1 || remaining <= 0) return 0
  if (months === 1) return remaining
  let value = basis / life
  if (card.depreciation_method === 'double_declining' && life > 2) {
    value = Math.max(book * 2 / life, remaining / months)
  } else if (card.depreciation_method === 'sum_of_years') {
    const years = Math.ceil(life / 12)
    const weight = years - Math.floor(elapsed / 12)
    value = basis * weight / (6 * years * (years + 1) - (years * 12 - life))
  }
  return Math.min(remaining, Math.max(1, Math.round(value)))
}

function atPeriod(state: DemoState, card: Card, period: Period): FixedAsset {
  const { charges, disposal_date, disposal_amount, disposal_period_id, ...fields } = card
  const disposed = disposal_date && disposal_date <= periodDates(period).max
  const history = Object.keys(charges).filter(key => key <= period.id)
  const accumulated = sum(history, key => charges[key])
  const next = monthly(card, accumulated, history.length)
  const firstMissing = state.periods.filter(p => p.id >= card.purchase_date.slice(0, 7) && p.id < period.id && !charges[p.id])
    .sort((a, b) => a.id.localeCompare(b.id))[0]
  const status = charges[period.id] ? 'recorded' : period.status === 'closed' ? 'closed'
    : period.id < card.purchase_date.slice(0, 7) ? 'before_purchase'
    : disposed ? 'inactive' : !next ? 'fully_depreciated'
    : firstMissing ? 'earlier_missing' : Object.keys(charges).some(key => key > period.id) || disposal_date
      ? 'later_recorded' : 'available'
  return {
    ...fields,
    ...(disposed ? { disposal_date, disposal_amount, disposal_period_id } : {}),
    status: disposed ? 'disposed' : 'in_use', depreciation_status: status,
    missing_depreciation_month: firstMissing?.id, monthly_depreciation: money(charges[period.id] ?? next),
    accumulated_depreciation: money(accumulated), net_value: money(cents(card.purchase_amount) - accumulated),
  }
}

function assetReport(items: FixedAsset[], period: Period) {
  const rows = items.filter(a => a.purchase_date <= periodDates(period).max)
  function totals(group: FixedAsset[]) {
    return {
      count: group.length, original: money(sum(group, a => cents(a.purchase_amount))),
      depreciation: money(sum(group, a => cents(a.accumulated_depreciation))),
      net: money(sum(group, a => cents(a.net_value))),
    }
  }
  const all = totals(rows)
  return {
    period, total_assets: rows.length, total_original_value: all.original,
    total_accumulated_depreciation: all.depreciation, total_net_value: all.net,
    legacy_balance_count: 0, undated_disposal_count: 0,
    by_category: [...new Set(rows.map(a => a.category))].map(category => ({
      category, ...totals(rows.filter(a => a.category === category)),
    })),
    by_status: [...new Set(rows.map(a => a.status))].map(status => {
      const { count, net } = totals(rows.filter(a => a.status === status))
      return { status, count, net_value: net }
    }),
  }
}

function saveCard(state: DemoState, cards: Card[], body: Card, previous?: Card) {
  if (previous?.disposal_date) throw new DemoError('已处置资产不能修改')
  if (!body.code?.trim() || !body.name?.trim() || !body.category?.trim()) throw new DemoError('请填写资产编码、名称和类别')
  if (cards.some(a => a.code === body.code.trim() && a !== previous)) throw new DemoError('资产编码已存在')
  const cost = cents(body.purchase_amount)
  const salvage = cents(body.salvage_value)
  if (cost <= 0 || salvage < 0 || salvage > cost || !Number.isInteger(body.useful_life_months)
    || body.useful_life_months < 1 || !['straight', 'double_declining', 'sum_of_years'].includes(body.depreciation_method)) {
    throw new DemoError('请核对资产原值、残值、使用月数与折旧方法')
  }
  const basis = {
    purchase_date: body.purchase_date, purchase_amount: money(cost), salvage_value: money(salvage),
    useful_life_months: body.useful_life_months, depreciation_method: body.depreciation_method,
  }
  const basisChanged = !previous || (Object.keys(basis) as (keyof typeof basis)[]).some(k => previous[k] !== basis[k])
  if (basisChanged) {
    if (previous && Object.keys(previous.charges).length) throw new DemoError('已有折旧记录，不能修改折旧依据')
    const period = state.periods.find(p => p.id === body.purchase_date?.slice(0, 7))
    if (!period || voucherDateError(period, body.purchase_date)) throw new DemoError('请选择开放期间内的购置日期')
  }
  const card = {
    ...basis, id: previous?.id ?? crypto.randomUUID(), code: body.code.trim(), name: body.name.trim(),
    category: body.category.trim(), created_at: previous?.created_at ?? new Date().toISOString(),
    dept_id: body.dept_id || null, charges: previous?.charges ?? {},
  }
  if (previous) cards[cards.indexOf(previous)] = card
  else cards.push(card)
  const latest = state.periods[0]
  return atPeriod(state, card, latest)
}

export function fixedAssets(state: DemoState, { path, method, params, body }: DemoRequest) {
  const cards = (state.extras.assetCards as Card[] | undefined) ?? seedCards()
  if (method === 'GET') {
    const period = params.period_id ? reportPeriod(state, params.period_id) : state.periods[0]
    const all = cards.map(a => atPeriod(state, a, period))
    if (path === '/fixed-assets/reports') return assetReport(all, period)
    if (path !== '/fixed-assets') return undefined
    const rows = all.filter(a => (!params.status || params.status === a.status)
      && (!params.category || a.category.includes(params.category)) && (!params.dept_id || a.dept_id === params.dept_id))
    return page(rows, params)
  }
  const match = /^\/fixed-assets\/([^/]+)(?:\/(depreciate|dispose))?$/.exec(path)
  const create = method === 'POST' && path === '/fixed-assets'
  if (!create && !(match && (match[2] ? method === 'POST' : method === 'PUT'))) return undefined
  const card = cards.find(a => a.id === match?.[1])
  if (!create && !card) throw new DemoError('资产不存在', 404)
  if (!body || typeof body !== 'object') throw new DemoError('请填写资产信息')
  if (!match?.[2] || !card) {
    const result = saveCard(state, cards, body as Card, card)
    state.extras.assetCards = cards
    return result
  }
  const data = body as { period_id: string; disposal_date: string; disposal_amount: string }
  const period = reportPeriod(state, data.period_id)
  if (period.status !== 'open' || card.disposal_date) throw new DemoError('期间已结账或资产已处置')
  const snapshot = atPeriod(state, card, period)
  if (match[2] === 'depreciate') {
    if (snapshot.depreciation_status !== 'available') throw new DemoError('该资产本期不可计提折旧')
    card.charges[period.id] = cents(snapshot.monthly_depreciation)
  } else {
    if (voucherDateError(period, data.disposal_date) || data.disposal_date < card.purchase_date
      || Object.keys(card.charges).some(key => key > period.id) || cents(data.disposal_amount) < 0) {
      throw new DemoError('请核对处置日期、处置金额及后续折旧记录')
    }
    card.disposal_date = data.disposal_date
    card.disposal_amount = money(cents(data.disposal_amount))
    card.disposal_period_id = period.id
  }
  state.extras.assetCards = cards
  return atPeriod(state, card, period)
}
