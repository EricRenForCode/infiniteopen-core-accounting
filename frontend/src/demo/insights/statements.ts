import type { Account } from '@/types/account'
import type { Period } from '@/types/period'
import type { BalanceSheetResponse, IncomeStatementResponse, StatementAmount } from '@/types/report'
import type { DemoRequest, DemoState } from '../contract'
import { balances, cents, money } from '../ledger'
import { getAccount, isIncomeClosing, net, posted, reportPeriod, sum } from './books'
import { cashFlow } from './cashFlow'

const template = { id: 'default', name: '一般企业（演示）' }
const sheets = [
  { ...template, type: 'balance_sheet', description: '按期初与期末列示资产、负债及所有者权益' },
  { ...template, type: 'income', description: '按月比较收入、费用及本年累计利润' },
  { ...template, type: 'cash_flow', description: '根据已记账凭证归集各项现金收付' },
]

// Signed cents internally. Only convert to decimal strings at the response boundary.
interface Line { key: string; name: string; closing: number; opening: number; prior: number }
function lines(layout: Record<string, string>) {
  return Object.entries(layout).map(([key, name]) => ({ key, name, closing: 0, opening: 0, prior: 0 }))
}

function amounts(rows: Line[], includePrior = false): StatementAmount {
  return {
    closing: money(sum(rows, r => r.closing)),
    opening: money(sum(rows, r => r.opening)),
    ...(includePrior ? { prior: money(sum(rows, r => r.prior)) } : {}),
  }
}

function section(label: string, rows: Line[], includePrior = false) {
  return {
    label, items: rows.map(row => ({ name: row.name, ...amounts([row], includePrior) })),
    subtotal: amounts(rows, includePrior),
  }
}

// Match the signed grouping in backend/app/api/v1/reports.py, including custom accounts.
function balanceKey({ code, type }: Account, keys: Set<string>) {
  if (type === 'revenue' || type === 'expense') return 'equity-4103'
  let prefix = code.slice(0, 4)
  if (['1002', '1012'].includes(prefix)) prefix = '1001'
  if (['1403', '1406', '1407', '1408'].includes(prefix)) prefix = '1405'
  if (prefix === '4104') prefix = '4103'
  const key = type + '-' + prefix
  if (keys.has(key)) return key
  if (type === 'equity') return 'equity'
  return type + (Number(prefix) >= (type === 'asset' ? 1600 : 2500) ? '-fixed' : '-current')
}

export function balanceSheet(state: DemoState, period: Period): BalanceSheetResponse {
  const groups = [
    ['流动资产', lines({
      'asset-1001': '货币资金', 'asset-1122': '应收账款', 'asset-1123': '预付账款',
      'asset-1221': '其他应收款', 'asset-1405': '存货', 'asset-current': '其他流动资产',
    })],
    ['非流动资产', lines({
      'asset-1601': '固定资产', 'asset-1602': '累计折旧', 'asset-1701': '无形资产', 'asset-fixed': '其他非流动资产',
    })],
    ['流动负债', lines({
      'liability-2001': '短期借款', 'liability-2202': '应付账款', 'liability-2211': '应付职工薪酬',
      'liability-2221': '应交税费', 'liability-2241': '其他应付款', 'liability-current': '其他流动负债',
    })],
    ['非流动负债', lines({ 'liability-2501': '长期借款', 'liability-fixed': '其他非流动负债' })],
    ['所有者权益', lines({
      'equity-4001': '实收资本', 'equity-4002': '资本公积', 'equity-4101': '盈余公积',
      'equity-4103': '未分配利润', equity: '其他权益',
    })],
  ] as const
  const all = groups.flatMap(g => g[1])
  const byKey = new Map(all.map(row => [row.key, row]))
  const keys = new Set(byKey.keys())
  for (const balance of balances(state, period.id)) {
    const account = getAccount(state, balance.account_id)
    const row = byKey.get(balanceKey(account, keys))!
    const sign = account.type === 'asset' ? 1 : -1
    row.opening += sign * (cents(balance.opening_debit) - cents(balance.opening_credit))
    row.closing += sign * (cents(balance.closing_debit) - cents(balance.closing_credit))
  }
  return {
    template, period, sections: groups.map(([label, rows]) => section(label, rows)),
    totals: {
      assets: amounts(all.filter(r => r.key.startsWith('asset'))),
      liabilities_equity: amounts(all.filter(r => !r.key.startsWith('asset'))),
    },
  }
}

export function income(state: DemoState, period: Period): IncomeStatementResponse {
  const groups = [
    ['一、营业收入', lines({ 6001: '营业收入', 6051: '其他业务收入' })],
    ['减：营业成本', lines({
      6401: '营业成本', 6402: '其他业务成本', 6403: '税金及附加', 6601: '销售费用',
      6602: '管理费用', 6603: '财务费用', 6701: '信用减值损失', expense: '其他费用',
    })],
    ['加：其他收益', lines({ 6101: '公允价值变动收益', 6111: '投资收益', 6301: '营业外收入', revenue: '其他收益' })],
    ['减：营业外支出', lines({ 6711: '营业外支出' })],
    ['减：所得税费用', lines({ 6801: '所得税费用' })],
  ] as const
  const all = groups.flatMap(g => g[1])
  const byKey = new Map(all.map(line => [line.key, line]))
  const prior = state.periods.find(p => p.year * 12 + p.month === period.year * 12 + period.month - 1)
  const yearIds = new Set(state.periods.filter(p => p.year === period.year && p.month <= period.month).map(p => p.id))
  for (const v of posted(state)) {
    if ((!yearIds.has(v.period_id) && v.period_id !== prior?.id) || isIncomeClosing(state, v)) continue
    for (const entry of v.entries) {
      const { code, type } = getAccount(state, entry.account_id)
      if (type !== 'expense' && type !== 'revenue') continue
      const row = byKey.get(code.slice(0, 4)) ?? byKey.get(type)!
      // Credit less debit gives each line's profit contribution, including refunds.
      const value = -net(entry)
      if (v.period_id === period.id) row.closing += value
      if (v.period_id === prior?.id) row.prior += value
      if (yearIds.has(v.period_id)) row.opening += value
    }
  }
  return {
    template, period, sections: groups.map(([label, rows]) => section(label, rows, !!prior)),
    totals: {
      revenue: amounts(groups[0][1], !!prior),
      operating_profit: amounts(all.filter(row => !['6301', '6711', '6801'].includes(row.key)), !!prior),
      net_profit: amounts(all, !!prior),
    },
  }
}

export function statement(state: DemoState, { path, params }: DemoRequest) {
  switch (path) {
    case '/statements/templates': return sheets
    case '/statements/balance-sheet': return balanceSheet(state, reportPeriod(state, params.period_id))
    case '/statements/income': return income(state, reportPeriod(state, params.period_id))
    case '/statements/cash-flow': return cashFlow(state, reportPeriod(state, params.period_id))
  }
}
