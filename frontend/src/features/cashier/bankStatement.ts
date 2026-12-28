// Local only. Original account numbers and the bank's own 凭证号 are not
// enterprise voucher identifiers and must not be included in an import.
type Cell = string | Date | boolean | null

export type StatementRow = {
  date: string
  summary: string
  debit: string
  credit: string
  counterparty?: string
  serial_no?: string
  statement_balance?: string
}

export type BankStatement = {
  format: '工行对账单' | '通用收支表'
  rows: StatementRow[]
  months: string[]
}

const maxBytes = 5 * 1024 * 1024
const maxRows = 10000

async function csv(bytes: ArrayBuffer): Promise<string[][]> {
  const { parse } = await import('csv-parse/browser/esm/sync')
  let text: string
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    try {
      text = new TextDecoder('gb18030', { fatal: true }).decode(bytes)
    } catch {
      throw new Error('CSV 编码无法识别，请另存为 UTF-8 或 GB18030。')
    }
  }
  try {
    // A bank export may have short metadata records above the column names.
    return parse(text, { bom: true, relax_column_count: true, max_record_size: 16384, to: maxRows + 1 })
  } catch {
    throw new Error('CSV 格式错误，请检查引号、分隔符及单行长度。')
  }
}

async function xlsx(bytes: ArrayBuffer): Promise<Cell[][]> {
  const [{ default: readXlsxFile }, { unzipSync }] = await Promise.all([
    import('read-excel-file/browser'), import('fflate'),
  ])
  const limit = 20 * 1024 * 1024
  let size = 0
  try {
    // Inspect the directory without expanding archive members.
    unzipSync(new Uint8Array(bytes), { filter: file => {
      size += file.originalSize
      return false
    } })
    if (size > limit) throw new Error()
    // Read the underlying decimal strings, avoiding binary rounding.
    const sheets = await readXlsxFile(bytes, { parseNumber: value => value })
    const nonempty = sheets.filter(sheet => sheet.data.length)
    if (nonempty.length === 1) return nonempty[0].data
  } catch {
    throw new Error(size > limit ? 'Excel 解压后超过 20 MB，请拆分文件。' : '无法读取 Excel，请确认是未加密的 .xlsx 文件。')
  }
  throw new Error('请将对账单单独保存为只有一个数据工作表的 .xlsx 文件。')
}

function parseDate(value: Cell, line: number): string {
  if (value instanceof Date && Number.isFinite(value.getTime())) return value.toISOString().slice(0, 10)
  const match = /^(\d{4})([-/])(\d{1,2})\2(\d{1,2})$/.exec(String(value).trim())
  if (match) {
    const date = match[1] + '-' + match[3].padStart(2, '0') + '-' + match[4].padStart(2, '0')
    const time = Date.parse(date)
    if (Number.isFinite(time) && new Date(time).toISOString().startsWith(date)) return date
  }
  throw new Error(`第 ${line} 行日期无效，请使用 YYYY-MM-DD 或 YYYY/M/D。`)
}

// The server uses NUMERIC(18, 2). Use integer cents, including for totals.
function cents(value: string, line: number, balance = false): bigint {
  if (!value && !balance) return 0n
  const match = /^(-?)(\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d{1,2}))?$/.exec(value)
  if (!match || (!balance && match[1]) || match[2].replaceAll(',', '').length > 16) {
    throw new Error(`第 ${line} 行${balance ? '余额' : '收付金额'}无效，请核对千位分隔符、正负号和小数位。`)
  }
  return BigInt(match[1] + match[2].replaceAll(',', '') + (match[3] ?? '').padEnd(2, '0'))
}

function money(value: bigint) {
  const digits = (value < 0n ? -value : value).toString().padStart(3, '0')
  return (value < 0n ? '-' : '') + digits.slice(0, -2) + '.' + digits.slice(-2)
}

function columns(table: Cell[][]) {
  const headings = table.slice(0, 20).map(row =>
    row.map(cell => String(cell ?? '').replace(/\s+/g, '').replace(/[(（]元[)）]$/, '')))
  const index = headings.findIndex(row => (row.includes('日期') || row.includes('交易日期')) && row.includes('摘要'))
  if (index < 0) throw new Error('未找到日期、摘要等列，请使用工行对账单或通用收支模板。')
  const names = headings[index]
  const column = (...labels: string[]) => {
    const matches = names.flatMap((name, i) => labels.includes(name) ? [i] : [])
    if (matches.length > 1) throw new Error(`“${labels[0]}”对应多列，请只保留一列。`)
    return matches[0] ?? -1
  }
  const icbc = ['交易类型', '凭证种类', '凭证号', '对方户名', '对方账号', '借方发生额', '贷方发生额', '余额']
    .every(name => names.includes(name))
  // ICBC reports movements from the bank's perspective. Only reverse
  // debit/credit on the known layout. Other files must name receipts/payments.
  const debit = icbc ? column('贷方发生额') : column('收入', '收入金额', '收款金额')
  const credit = icbc ? column('借方发生额') : column('支出', '支出金额', '付款金额')
  if (debit < 0 || credit < 0) throw new Error('无法判断借贷方向，请使用工行原始表头，或明确标注收入和支出两列。')
  const currency = headings.slice(0, index).find(row => /^币种[:：]?$/.test(row[0]))
  if (currency && !['人民币', 'CNY', 'RMB'].includes(currency[1])) throw new Error('只支持人民币对账单，请核对币种。')
  return {
    index, icbc, debit, credit, width: names.length,
    date: column('日期', '交易日期'), summary: column('摘要'),
    counterparty: column('对方户名', '对方单位', '交易对手'),
    serial: column('银行流水号', '流水号', '交易流水号'),
    balance: column('余额', '账户余额'), currency: column('币种'),
  }
}

export async function parseBankStatement(bytes: ArrayBuffer, filename: string): Promise<BankStatement> {
  if (!bytes.byteLength || bytes.byteLength > maxBytes) throw new Error('请选择非空且不超过 5 MB 的文件。')
  const isExcel = /\.xlsx$/i.test(filename)
  if (!isExcel && !/\.csv$/i.test(filename)) throw new Error('请使用 .csv 或 .xlsx 文件，旧版 .xls 请先另存为 .xlsx。')
  const table = await (isExcel ? xlsx(bytes) : csv(bytes))
  if (table.length > maxRows) throw new Error('表格超过 10,000 行，请拆分后导入。')
  const col = columns(table)
  const serials = new Set<string>()
  const entries: { line: number; row: StatementRow; net: bigint; balance?: bigint }[] = []
  for (let i = col.index + 1; i < table.length; i++) {
    const cells = table[i]
    const line = i + 1
    const text = (index: number) => String(cells[index] ?? '').trim()
    if (!cells.some((_, j) => text(j))) continue
    if (cells.length !== col.width) throw new Error(`第 ${line} 行列数与表头不同，请检查逗号和引号。`)
    if (col.currency >= 0 && !['人民币', 'CNY', 'RMB'].includes(text(col.currency))) {
      throw new Error(`第 ${line} 行币种有误，只支持人民币。`)
    }
    const date = parseDate(cells[col.date], line)
    const summary = text(col.summary)
    const counterparty = text(col.counterparty)
    const serial_no = text(col.serial)
    if (!summary || summary.length > 200) throw new Error(`第 ${line} 行摘要须为 1 至 200 字。`)
    if (counterparty.length > 200 || serial_no.length > 50) throw new Error(`第 ${line} 行对方户名或流水号过长。`)
    if (serial_no && serials.has(serial_no)) throw new Error(`第 ${line} 行流水号重复，请核对后再导入。`)
    if (serial_no) serials.add(serial_no)
    const debit = cents(text(col.debit), line)
    const credit = cents(text(col.credit), line)
    if (!!debit === !!credit) throw new Error(`第 ${line} 行须有且只有一侧收付金额大于零。`)
    const balance = col.balance === -1 ? undefined : cents(text(col.balance), line, true)
    const row: StatementRow = { date, summary, debit: money(debit), credit: money(credit) }
    if (counterparty) row.counterparty = counterparty
    if (serial_no) row.serial_no = serial_no
    if (balance !== undefined) row.statement_balance = money(balance)
    entries.push({ line, row, net: debit - credit, balance })
  }
  if (!entries.length) throw new Error('文件中没有可导入的流水。')
  if (entries[0].row.date > entries[entries.length - 1].row.date) entries.reverse()
  const first = entries[0]
  if (first.balance !== undefined) {
    const opening = first.balance - first.net
    if (opening <= -(10n ** 18n) || opening >= 10n ** 18n) {
      throw new Error(`第 ${first.line} 行推算的期初余额超出范围，请核对收付方向和余额。`)
    }
  }
  for (let i = 1; i < entries.length; i++) {
    const prev = entries[i - 1], cur = entries[i]
    if (prev.row.date > cur.row.date) throw new Error(`第 ${cur.line} 行日期乱序，请按银行交易顺序排列。`)
    if (prev.balance !== undefined && prev.balance + cur.net !== cur.balance) {
      throw new Error(`第 ${cur.line} 行余额与前一笔不符，请核对收付方向、交易顺序和缺失流水。`)
    }
  }
  const rows = entries.map(item => item.row)
  return { format: col.icbc ? '工行对账单' : '通用收支表', rows, months: [...new Set(rows.map(row => row.date.slice(0, 7)))] }
}

export function statementMonth(statement: BankStatement, year: number, month: number) {
  const key = year + '-' + String(month).padStart(2, '0')
  const rows = statement.rows.filter(row => row.date.startsWith(key))
  const first = rows[0]
  const opening = first?.statement_balance === undefined ? undefined
    : money(cents(first.statement_balance, 1, true) - cents(first.debit, 1) + cents(first.credit, 1))
  const income = money(rows.reduce((sum, row) => sum + cents(row.debit, 1), 0n))
  const expense = money(rows.reduce((sum, row) => sum + cents(row.credit, 1), 0n))
  return { key, rows, opening, closing: rows.at(-1)?.statement_balance, income, expense }
}
