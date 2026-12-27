import type { Period } from '@/types/period'
import { DemoError, type DemoRequest, type DemoState } from '../contract'
import { balances, cents, handleLedger, money } from '../ledger'
import { label } from '../ledger/common'
import { reportPeriod } from './books'
import { cashFlow } from './cashFlow'
import { dashboard } from './ledgers'
import { balanceSheet, income } from './statements'

const samples = [
  ['management', /管理费|办公费/, '管理费用', '扣除损益结转后，汇总管理费用的借方发生额减贷方发生额。'],
  ['bank', /银行|存款/, '银行存款余额', '取银行存款科目的期末借方余额减贷方余额。'],
  ['flow', /现金流/, '现金净增加额', '合计本期全部现金科目的已记账净发生额。'],
  ['cash', /现金/, '库存现金余额', '取库存现金科目的期末借方余额减贷方余额。'],
  ['income', /收入|营收|销售额/, '营业收入', '汇总利润表中的本期营业收入和其他业务收入。'],
  ['profit', /利润|盈利/, '净利润', '汇总本期已记账的损益科目，扣除结转分录。'],
  ['unreviewed', /未审核|未审/, '未审核凭证', '合计草稿、待审核和已退回凭证。'],
  ['pending', /待审核|待审/, '待审核凭证', '统计已提交且等待审核的凭证。'],
  ['draft', /草稿/, '草稿凭证', '统计本期处于草稿状态的凭证。'],
  ['vouchers', /凭证/, '凭证总数', '合计本期所有状态的凭证。'],
] as const
type Metric = typeof samples[number][0]

function answer(state: DemoState, period: Period, key: Metric) {
  switch (key) {
    case 'management': {
      const line = income(state, period).sections.flatMap(s => s.items).find(i => i.name === '管理费用')!
      return money(-cents(line.closing))
    }
    case 'bank':
    case 'cash': {
      const account = state.accounts.find(a => a.code === (key === 'cash' ? '1001' : '1002'))!
      const row = balances(state, period.id).find(r => r.account_id === account.id)!
      return money(cents(row.closing_debit) - cents(row.closing_credit))
    }
    case 'income': return income(state, period).totals.revenue!.closing
    case 'profit': return income(state, period).totals.net_profit!.closing
    case 'flow': return cashFlow(state, period).totals.net_increase!.closing
    default: {
      const counts = dashboard(state, period).voucher_counts
      if (key === 'pending') return counts.submitted
      if (key === 'unreviewed') return counts.submitted + counts.rejected + counts.draft
      return key === 'draft' ? counts.draft : counts.total
    }
  }
}

function query(state: DemoState, question: string, period: Period, context?: string) {
  const followUp = /^(那|再看)?(上个?月|本月|这个月|这月)(呢|多少)?[？?]?$/.test(question)
  const sample = samples.find(([, pattern]) => pattern.test(question))
    ?? (followUp && samples.find(([key]) => context === 'sample-' + key))
  if (!sample) throw new DemoError('本地示例支持管理费用、现金、营收、利润和凭证数量。试试“本月净利润多少？”')
  if (/上个?月/.test(question)) {
    const previous = state.periods.find(p => p.year * 12 + p.month === period.year * 12 + period.month - 1)
    if (!previous) throw new DemoError('演示账套中没有上月数据')
    period = previous
  }
  const [key, , name, explanation] = sample
  const value = answer(state, period, key)
  // Use an opaque, bounded metric key for a follow-up. No user text or generated SQL is persisted.
  return {
    conversation_id: 'sample-' + key, question, sql: explanation, execution_time_ms: 0,
    columns: ['演示期间', name + (typeof value === 'number' ? '（张）' : '（元）')],
    rows: [[period.id, value]], row_count: 1,
  }
}

function suggest(state: DemoState, description: string) {
  const amount = description.replace(/[,，]/g, '').match(/(\d+(?:\.\d+)?)\s*元/)
  const sale = /销售|卖出/.test(description)
  if (!amount || cents(amount[1]) <= 0 || /退货|退款|赊销/.test(description)
    || (!sale && !/办公|差旅|租金|房租|管理费/.test(description))) {
    throw new DemoError('本地示例支持日常费用和销售收款。试试“银行支付差旅费 500 元”')
  }
  const cash = /现金/.test(description) ? '1001' : '1002'
  const codes = sale ? [cash, '6001'] : ['6602', cash]
  const entries = codes.map((code, index) => {
    const account = state.accounts.find(a => a.code === code && a.is_enabled)
    if (!account) throw new DemoError('演示科目不可用')
    const value = cents(amount[1]) / 100
    return {
      account, row_number: index + 1, summary: description, auxiliaries: [],
      debit_amount: index ? 0 : value, credit_amount: index ? value : 0,
    }
  })
  return {
    conversation_id: 'sample-voucher', entries, matched_accounts: entries.map(e => e.account.name),
    is_balanced: true, ai_notes: '本地示例按' + (sale ? '销售收款' : '日常管理费用') + '展示分录，未自动制单。请自行核对科目和金额。',
  }
}

function interpret(state: DemoState, period: Period, type: string) {
  let interpretation: string
  let highlights: string[]
  if (type === 'income') {
    const { revenue, net_profit } = income(state, period).totals
    interpretation = '本期净利润为 ' + net_profit!.closing + ' 元。'
    highlights = ['本期营业收入 ' + revenue!.closing + ' 元', '本年累计净利润 ' + net_profit!.opening + ' 元']
  } else if (type === 'balance_sheet') {
    const { assets, liabilities_equity } = balanceSheet(state, period).totals
    interpretation = '资产合计为 ' + assets.closing + ' 元，' + (assets.closing === liabilities_equity.closing
      ? '与负债及所有者权益合计相等。' : '与负债及所有者权益合计不一致，请核对账簿。')
    highlights = ['期初资产 ' + assets.opening + ' 元', '本期资产净变化 ' + money(cents(assets.closing) - cents(assets.opening)) + ' 元']
  } else if (type === 'cash_flow') {
    const { operating, net_increase } = cashFlow(state, period).totals
    interpretation = '本期现金净增加额为 ' + net_increase!.closing + ' 元。'
    highlights = ['经营活动现金流量净额 ' + operating!.closing + ' 元']
  } else throw new DemoError('演示模式不支持此报表')
  const counts = dashboard(state, period).voucher_counts
  const pending = counts.total - counts.posted - counts.reversed
  return {
    period_id: period.id, report_type: type, highlights, interpretation: '本地示例 · ' + period.id + ' ' + interpretation,
    warnings: pending ? ['还有 ' + pending + ' 张凭证未记账，尚未计入本期报表。'] : [],
  }
}

export function assistant(state: DemoState, { path, body, params }: DemoRequest) {
  const input = (body ?? {}) as Record<string, string>
  const current = state.periods.findLast(p => p.status === 'open') ?? state.periods[0]
  switch (path) {
    case '/ai/query': return query(state, label(input.question, '问题', 500),
      reportPeriod(state, input.period_id || current?.id), input.conversation_id)
    case '/ai/voucher/generate':
      reportPeriod(state, input.period_id)
      return suggest(state, label(input.description, '交易说明', 500))
    case '/ai/reports/interpret': return interpret(state, reportPeriod(state, input.period_id), input.report_type)
    case '/ai/period/check': return handleLedger(state, { path: '/carry-forward/check', method: 'GET', body: undefined, params })
  }
}
