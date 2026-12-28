import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { strToU8, zipSync } from 'fflate'
import BankJournal from '@/features/cashier/BankJournal'
import { parseBankStatement, statementMonth } from '@/features/cashier/bankStatement'
import api from '@/lib/api'

afterEach(() => vi.restoreAllMocks())

// Synthetic values only. This bank's 凭证号 may repeat on unrelated rows.
const icbc = [
  '账号: ,0000****',
  '户名: ,测试公司',
  '开户行: ,测试支行',
  '币种: ,人民币',
  '日期,交易类型,凭证种类,凭证号,对方户名,对方账号,摘要,借方发生额,贷方发生额,余额',
  '2026/1/5,转账,其他,000,甲公司,012****,"设备,采购","1,200.01",0,"1,000.09"',
  '2026/1/5,转账,其他,000,,,"退回款项",0,0.01,"1,000.10"',
  '2026/2/3,转账,其他,000,,,销售回款,0,0.20,"1,000.30"',
  '2026/3/8,转账,其他,000,,,转账手续费,1.10,0,999.20',
].join('\r\n')

function csv(text: string) {
  return parseBankStatement(new TextEncoder().encode(text).buffer, 'statement.csv')
}

it('isolates periods, preserves ICBC direction and cents, and excludes bank account and document numbers', async () => {
  const statement = await csv(icbc)
  expect(statement.months).toEqual(['2026-01', '2026-02', '2026-03'])
  const january = statementMonth(statement, 2026, 1)
  expect(january).toMatchObject({ opening: '2200.10', income: '0.01', expense: '1200.01', closing: '1000.10' })
  expect(january.rows).toHaveLength(2)
  expect(january.rows[0]).toEqual({
    date: '2026-01-05', summary: '设备,采购', debit: '0.00', credit: '1200.01',
    counterparty: '甲公司', statement_balance: '1000.09',
  })
  expect(statementMonth(statement, 2026, 2).opening).toBe(january.closing)
  expect(statementMonth(statement, 2026, 3).opening).toBe('1000.30')
  expect(statementMonth(statement, 2025, 1).rows).toEqual([])
  await expect(csv(icbc.replace('1,000.30', '1,000.33'))).rejects.toThrow('第 8 行余额')
  await expect(csv(icbc.replace('1,000.09', '9999999999999999.99'))).rejects.toThrow('期初余额超出范围')
  await expect(csv(icbc.replace('0,0.01', '0.01,0'))).rejects.toThrow('核对收付方向')
  await expect(csv(icbc.replace('人民币', '美元'))).rejects.toThrow('币种')
})

it('rejects oversized or unsupported files before submitting any rows', async () => {
  await expect(parseBankStatement(new ArrayBuffer(5 * 1024 * 1024 + 1), '报告.xlsx')).rejects.toThrow('5 MB')
  await expect(parseBankStatement(new ArrayBuffer(6), '报告.xls')).rejects.toThrow('另存为')
  await expect(csv('日期,摘要,收入,支出\n' + '2026/1/1,收款,1,0\n'.repeat(10000))).rejects.toThrow('10,000')
})

it('recognizes GB18030 and UTF-8 BOM templates and preserves serial number zeroes', async () => {
  // 日期,摘要,收入,支出 followed by a single receipt
  const hex = 'c8d5c6da2cd5aad2aa2ccad5c8eb2cd6a7b3f60d0a323032362d30362d30312ccad5bfee2c312e30312c30'
  const bytes = new Uint8Array(hex.match(/../g)!.map(byte => parseInt(byte, 16)))
  const gb = await parseBankStatement(bytes.buffer, 'statement.CSV')
  expect(gb.rows[0]).toMatchObject({ summary: '收款', debit: '1.01' })
  const template = await csv('\ufeff日期,摘要,收入,支出,对方户名,流水号\n2026-06-01,转账,,2,乙,00013')
  expect(template.rows[0]).toMatchObject({ credit: '2.00', serial_no: '00013' })
})

it.each([
  ['日期,摘要,借方发生额,贷方发生额\n2026/1/2,付款,1,0', '方向'],
  ['日期,摘要,收入,支出\n2026/2/29,收款,2,', '日期无效'],
  ['日期,摘要,收入,支出\n2026/1/2,收款,2.001,', '金额无效'],
  ['日期,摘要,收入,支出\n2026/1/2,收款,"1,00.55",', '金额无效'],
  ['日期,摘要,收入,支出\n2026/1/2,收款,12,12', '一侧'],
  ['日期,摘要,收入,支出,流水号\n2026/1/2,收款,1,,02\n2026/1/3,收款,2,,02', '流水号重复'],
  ['日期,摘要,收入,支出\n2026/1/2,付款,0,1,000', '列数'],
])('rejects unsafe statement %s', async (text, error) => {
  await expect(csv(text)).rejects.toThrow(error)
})

it('reads a real XLSX workbook with numeric cells and an Excel date', async () => {
  const sheet = [
    '<worksheet><sheetData><row r="1">',
    ...['日期', '摘要', '收入', '支出'].map((value, i) =>
      `<c r="${'ABCD'[i]}1" t="inlineStr"><is><t>${value}</t></is></c>`),
    '</row><row r="2"><c r="A2" t="n" s="1"><v>46023</v></c>',
    '<c r="B2" t="inlineStr"><is><t>测试款</t></is></c>',
    '<c r="C2" t="n"><v>123.01</v></c></row></sheetData></worksheet>',
  ].join('')
  const file = zipSync({
    'xl/workbook.xml': strToU8('<workbook><sheets><sheet name="明细" sheetId="1" r:id="rId1"/></sheets></workbook>'),
    'xl/_rels/workbook.xml.rels': strToU8('<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/></Relationships>'),
    'xl/styles.xml': strToU8('<styleSheet><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>'),
    'xl/worksheets/sheet1.xml': strToU8(sheet),
  })
  const statement = await parseBankStatement(new Uint8Array(file).buffer, '银行.xlsx')
  expect(statement.rows).toEqual([{ date: '2026-01-01', summary: '测试款', debit: '123.01', credit: '0.00' }])
})

it('previews the selected month without posting and imports one open month at a time', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [3, 2, 1].map(month => ({
    id: 'month-' + month, year: 2026, month, status: month === 3 ? 'closed' : 'open',
  })) })
  client.setQueryData(['accounts', 'tree'], [
    { id: 'bank', code: '1002', name: '银行存款', children: [], is_cash: true },
  ])
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { imported: 2 } })
  vi.spyOn(api, 'get').mockImplementation(async () => ({ data: {
    account: { code: '1002', name: '银行存款' },
    opening_balance: '0.00', can_set_opening: !post.mock.calls.length, rows: [],
  } }))
  render(<QueryClientProvider client={client}><BankJournal /></QueryClientProvider>)
  fireEvent.click(screen.getByText('选择现金或银行科目'))
  fireEvent.click(screen.getByText('银行存款'))
  fireEvent.change(screen.getByLabelText('会计期间'), { target: { value: 'month-1' } })
  fireEvent.click(screen.getByRole('button', { name: '导入流水' }))
  fireEvent.change(screen.getByLabelText('银行流水文件'), { target: { files: [new File([icbc], '银行.csv')] } })
  await screen.findByText(/本次仅导入 2026-01 的 2 笔/)
  expect(screen.getByText(/最早月份 2026-01/)).toBeVisible()
  expect(screen.getByText(/与系统启账期初 0.00 元不同/)).toBeVisible()
  expect(screen.getByText('设备,采购')).toBeVisible()
  expect(screen.queryByText('销售回款')).toBeNull()
  expect(screen.getByRole('option', { name: '2026-03（已结账）' })).toBeDisabled()
  expect(post).not.toHaveBeenCalled()
  const submit = screen.getByRole('button', { name: '确认导入' })
  fireEvent.click(submit)
  await screen.findByText(/2026-01 已导入 2 条流水/)
  expect(submit).toBeDisabled()
  const statement = await csv(icbc)
  expect(post).toHaveBeenCalledWith('/bank-journals/import', {
    account_id: 'bank', period_id: 'month-1', opening_balance: '2200.10', rows: statement.rows.slice(0, 2),
  })
  fireEvent.change(screen.getByLabelText('导入月份'), { target: { value: '2026-02' } })
  await waitFor(() => expect(submit).toBeEnabled())
  fireEvent.click(submit)
  await waitFor(() => expect(post).toHaveBeenLastCalledWith('/bank-journals/import', {
    account_id: 'bank', period_id: 'month-2', rows: [statement.rows[2]],
  }))
})
