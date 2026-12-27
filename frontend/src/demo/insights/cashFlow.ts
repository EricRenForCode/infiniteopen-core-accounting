import type { Account } from '@/types/account'
import type { Period } from '@/types/period'
import type { CashFlowStatementResponse } from '@/types/report'
import { DemoError, type DemoState } from '../contract'
import { money } from '../ledger'
import { getAccount, net, posted, sum } from './books'

const labels = {
  operating: '一、经营活动产生的现金流量',
  investing: '二、投资活动产生的现金流量',
  financing: '三、筹资活动产生的现金流量',
  unclassified: '四、待核对收付',
}
type Category = keyof typeof labels
const receipt = '销售商品、提供劳务收到的现金'
const payment = '购买商品、接受劳务支付的现金'
const recovery = '收回投资收到的现金'
const purchase = '购建固定资产、无形资产支付的现金'
const borrowing = '取得借款收到的现金'
const repayment = '偿还债务支付的现金'

// Keep counterpart categories consistent with backend/app/services/cash_flow.py.
function classify(account: Account, inflow: boolean): [Category, string] {
  const code = account.code.slice(0, 4)
  if (account.type === 'liability' && ['2001', '2501', '2502'].includes(code)) {
    return ['financing', inflow ? borrowing : repayment]
  }
  if (account.type === 'equity' && ['4001', '4002'].includes(code)) {
    return ['financing', inflow ? '吸收投资收到的现金' : '退还投资支付的现金']
  }
  if (!inflow && ((account.type === 'liability' && ['2231', '2232'].includes(code))
    || (account.type === 'equity' && code === '4104'))) {
    return ['financing', '分配股利、利润或偿付利息支付的现金']
  }
  if (account.type === 'asset' && ['1601', '1604', '1605', '1606', '1701'].includes(code)) {
    return ['investing', inflow ? '处置固定资产、无形资产收到的现金' : purchase]
  }
  if (account.type === 'asset' && ['1101', '1501', '1502', '1503', '1511', '1521'].includes(code)) {
    return ['investing', inflow ? recovery : '投资支付的现金']
  }
  if (account.type === 'revenue' && code === '6111') {
    return ['investing', inflow ? '取得投资收益收到的现金' : '投资支付的现金']
  }
  return ['operating', inflow ? receipt : payment]
}

export function cashFlow(state: DemoState, period: Period): CashFlowStatementResponse {
  const groups: Record<Category, Map<string, number>> = {
    operating: new Map([[receipt, 0], [payment, 0]]),
    investing: new Map([[recovery, 0], [purchase, 0]]),
    financing: new Map([[borrowing, 0], [repayment, 0]]),
    unclassified: new Map(),
  }
  const vouchers = new Map(posted(state).map(v => [v.id, v]))
  let increase = 0
  for (const v of vouchers.values()) {
    if (v.period_id !== period.id) continue
    increase += sum(v.entries, e => getAccount(state, e.account_id).is_cash ? net(e) : 0)
    // Reverse on the original row, even when the source was posted in an earlier month.
    let sign = 1
    let source = v
    const visited = new Set([v.id])
    while (source.reversed_voucher_id) {
      const original = vouchers.get(source.reversed_voucher_id)
      if (!original || visited.has(original.id)) throw new DemoError('冲销关系不完整，请核对原凭证')
      visited.add(original.id)
      source = original
      sign *= -1
    }
    for (const direction of [1, -1]) {
      let cash = 0
      const counterpart = new Map<string, { category: Category; value: number }>()
      for (const entry of source.entries) {
        const account = getAccount(state, entry.account_id)
        const value = direction * net(entry)
        if (account.is_cash && value > 0) cash += value
        if (account.is_cash || value >= 0) continue
        const [category, name] = classify(account, direction > 0)
        counterpart.set(name, { category, value: (counterpart.get(name)?.value ?? 0) - value })
      }
      if (!cash || !counterpart.size) continue
      const gross = sum([...counterpart.values()], row => row.value)
      // Without an explicit split, never guess which part of a mixed voucher was paid.
      if (cash < gross && counterpart.size > 1) {
        const key = '待核对' + (direction > 0 ? '收款' : '付款') + '（凭证 ' + source.voucher_no + '）'
        groups.unclassified.set(key, (groups.unclassified.get(key) ?? 0) + direction * sign * cash)
      } else {
        for (const [name, { category, value }] of counterpart) {
          const lines = groups[category]
          lines.set(name, (lines.get(name) ?? 0) + direction * sign * Math.min(cash, value))
        }
      }
    }
  }
  const sections = []
  const totals: CashFlowStatementResponse['totals'] = { net_increase: { closing: money(increase), opening: '0.00' } }
  let allocated = 0
  for (const key of Object.keys(groups) as Category[]) {
    const entries = [...groups[key]].filter(([, value]) => key !== 'unclassified' || value)
    if (!entries.length) continue
    const total = sum(entries, ([, value]) => value)
    allocated += total
    const subtotal = { closing: money(total), opening: '0.00' }
    const items = entries.map(([name, value]) => ({ name, closing: money(value), opening: '0.00' }))
    sections.push({ label: labels[key], items, subtotal })
    if (key !== 'unclassified') totals[key] = subtotal
  }
  if (allocated !== increase) throw new DemoError('现金科目与现金收付不一致，请核对凭证')
  return { period, template: { id: 'default', name: '一般企业（演示）' }, sections, totals }
}
