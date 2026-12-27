import type { Voucher } from '@/features/vouchers/useVouchers'
import type { Account } from '@/types/account'
import type { AuxTypeValue } from '@/lib/constants'
import type { DemoState } from '../contract'
import { demoUser } from './users'
import { carryLines, entry } from './entries'
import { documentSamples } from './samples'

const created = '2026-01-01T00:00:00Z'
const chart: [string, string, Account['type'], Account['dc_type'], AuxTypeValue?][] = [
  ['1001', '库存现金', 'asset', 'D'],
  ['1002', '银行存款', 'asset', 'D'],
  ['1122', '应收账款', 'asset', 'D', '单位'],
  ['1405', '库存商品', 'asset', 'D'],
  ['1601', '固定资产', 'asset', 'D'],
  ['1602', '累计折旧', 'asset', 'C'],
  ['2202', '应付账款', 'liability', 'C', '单位'],
  ['2211', '应付职工薪酬', 'liability', 'C'],
  ['2221', '应交税费', 'liability', 'C'],
  ['4001', '实收资本', 'equity', 'C'],
  ['4103', '本年利润', 'equity', 'C'],
  ['4104', '利润分配', 'equity', 'C'],
  ['6001', '主营业务收入', 'revenue', 'C'],
  ['6401', '主营业务成本', 'expense', 'D'],
  ['6601', '销售费用', 'expense', 'D', '部门'],
  ['6602', '管理费用', 'expense', 'D'],
  ['6603', '财务费用', 'expense', 'D'],
  ['6801', '所得税费用', 'expense', 'D'],
]

function entities(prefix: string, names: string[]) {
  return names.map((name, index) => {
    const code = prefix + '00' + (index + 1)
    return { id: 'entity-' + code, code, name, is_enabled: true, created_at: created }
  })
}

function seedMonth(state: DemoState, month: number) {
  const closed = month < 6
  const periodId = '2026-' + String(month).padStart(2, '0')
  const end = new Date(Date.UTC(2026, month, 0)).toISOString().slice(0, 10)
  const author = demoUser({ role: 'finance_staff' })
  const reviewer = demoUser({ role: 'finance_manager' })
  state.periods.unshift({
    id: periodId, year: 2026, month, status: closed ? 'closed' : 'open',
    ...(closed && { closed_at: end + 'T12:00:00Z', closed_by: reviewer.id }),
  })
  let serial = 0
  function add(day: number, summary: string, debit: string, credit: string, amount: number, draft = false) {
    const date = day === 0 ? end : periodId + '-' + String(day).padStart(2, '0')
    const time = date + 'T08:00:00Z'
    const id = 'seed-' + periodId + '-' + ++serial
    const lines = [debit, credit].map((code, i) => {
      const account = state.accounts.find(a => a.code === code)!
      const line = entry(account, amount * (i === 0 ? 100 : -100), summary, i + 1, id)
      if (account.is_quantity) {
        line.quantity = String(amount / 1000)
        line.price = '1000.00'
      }
      if (account.aux_types.includes('单位')) {
        const counterparty = state.auxiliaries.单位[code === '1122' ? 0 : 1]
        line.auxiliaries.push({ id: line.id + '-aux', aux_type: '单位', counterparty })
      }
      if (account.aux_types.includes('部门')) {
        line.auxiliaries.push({ id: line.id + '-aux', aux_type: '部门', department: state.auxiliaries.部门[0] })
      }
      return line
    })
    const voucher: Voucher = {
      id, voucher_no: '记-' + periodId + '-' + String(serial).padStart(3, '0'),
      date, period_id: periodId, attachments: 0, status: draft ? 'draft' : 'posted',
      source: 'manual', rejections: [], creator_id: author.id, creator_name: author.display_name,
      auditor_id: draft ? null : reviewer.id, auditor_name: draft ? null : reviewer.display_name,
      posted_at: draft ? null : time, entries: lines, created_at: time, updated_at: time,
    }
    state.vouchers.push(voucher)
  }
  add(2, '批发渠道销售商品', '1122', '6001', 1550000 + month * 32000)
  add(3, '直营网店货款到账', '1002', '6001', 840000 + month * 9000)
  add(4, '商品采购入库', '1405', '2202', 1390000 + month * 24000)
  add(6, '银行支付到期货款', '2202', '1002', 1270000 + month * 20000)
  add(8, '经销商回款到账', '1002', '1122', 1480000 + month * 30000)
  add(10, '办公室租金', '6602', '1002', 48000)
  add(12, '渠道推广服务费', '6601', '1002', 85000 + month * 2000)
  add(14, '提取备用金', '1001', '1002', 10000)
  add(15, '快递及零星杂费', '6602', '1001', 6300 + month * 100)
  add(17, '银行结算手续费', '6603', '1002', 1800 + month * 50)
  add(20, '计提职工薪酬', '6602', '2211', 320000 + month * 3500)
  add(21, '发放职工薪酬', '2211', '1002', 320000 + month * 3500)
  add(23, '计提企业所得税', '6801', '2221', 128000 + month * 2100)
  add(25, '结转已售商品成本', '6401', '1405', 1340000 + month * 17000)
  if (closed) {
    add(26, '计提设备折旧', '6602', '1602', 20000)
    const last = state.vouchers.at(-1)!
    const id = 'seed-carry-' + periodId
    const time = end + 'T10:00:00Z'
    state.vouchers.push({
      ...last, id, date: end, voucher_no: '结-' + periodId + '-001', source: 'carry_forward',
      created_at: time, updated_at: time, posted_at: time, entries: carryLines(state, periodId, id),
    })
  } else {
    add(26, '增补样品销售回款', '1002', '6001', 88000)
    add(27, '支付季度预缴所得税', '2221', '1002', 320000)
    add(28, '支付仓储服务费', '6602', '1002', 12500)
    add(29, '支付设备维护费', '6602', '1002', 4200)
    add(30, '办公用品采购', '6602', '1002', 1000, true)
  }
}

/** No persisted users, credentials, files or database exports are used to initialize a demo. */
export function createDemoState(): DemoState {
  const state: DemoState = {
    role: 'finance_staff',
    accounts: chart.map(([code, name, type, dc_type, aux]) => ({
      id: 'a-' + code, code, name, type, dc_type, parent_id: null, level: 1,
      is_cash: ['1001', '1002'].includes(code), is_enabled: true,
      is_quantity: code === '1405', quantity_unit: code === '1405' ? '台' : undefined,
      aux_types: aux ? [aux] : [], created_at: created, updated_at: created,
    })),
    opening: {
      'a-1001': 2_000_000, 'a-1002': 600_000_000, 'a-1122': 100_000_000, 'a-1601': 240_000_000,
      'a-1602': -30_000_000, 'a-2202': -52_000_000, 'a-4001': -860_000_000,
    },
    periods: [], vouchers: [], extras: {},
    auxiliaries: {
      部门: entities('D', ['销售部', '运营部', '财务部']),
      个人: entities('E', ['演示员工甲', '演示员工乙']),
      单位: entities('C', ['示例经销商', '示例供应商']),
      项目: entities('P', ['渠道建设', '智能仓储']),
    },
    templates: [{
      id: 'office', name: '银行支付办公费用', description: '付款后登记日常办公费用', category: '管理费用',
      is_enabled: true,
      entries: [
        { account_id: 'a-6602', summary: '办公费用', dc_side: 'debit', auxiliaries: [] },
        { account_id: 'a-1002', summary: '办公费用', dc_side: 'credit', auxiliaries: [] },
      ],
    }],
    documents: documentSamples(),
  }
  for (let month = 1; month <= 6; month++) seedMonth(state, month)
  return state
}
