import type { Change, ReconData } from '@/features/cashier/reconciliation'
import type { JournalData, JournalRow } from '@/features/cashier/journal'
import { periodDates, voucherDateError } from '@/lib/periodDates'
import type { Account } from '@/types/account'
import type { Period } from '@/types/period'
import { DemoError, type DemoRequest, type DemoState } from '../contract'
import { cents, createDemoState, money } from '../ledger'
import { ensure, label, openPeriod } from '../ledger/common'
import { demoUser } from '../ledger/users'
import { matchRows, net, type SavedMatches } from './bankMatching'
import { getAccount, openingBalance, posted, reportPeriod, sum, validateRange } from './books'

type Row = Omit<JournalRow, 'balance'>
type CashBook = { opening: number; rows: Row[] }
type MovementInput = Partial<Row> & { statement_balance?: string; confirmed_matches?: number }
type Input = MovementInput & Pick<Change, 'bank_entry_id' | 'voucher_entry_id'> & {
  account_id: string; period_id: string; rows: MovementInput[]; opening_balance?: string
}

function bookRows(state: DemoState, account: Account, period?: Period) {
  return posted(state, period).flatMap(v => v.entries.filter(e => e.account_id === account.id).map(e => ({
    id: e.id, row_number: e.row_number, date: v.date, summary: e.summary, debit: e.debit_amount, credit: e.credit_amount,
    voucher_id: v.id, voucher_no: v.voucher_no, serial_no: null, counterparty: null,
  })))
}

/** Derive only the initial bank statement from the pristine fixture. A newly posted
 * voucher (including an original draft) must not silently add a receipt to the bank. */
function initialBook(state: DemoState, account: Account, bank: boolean): CashBook {
  const standard = account.code === (bank ? '1002' : '1001')
  const rows = standard ? bookRows(createDemoState(), account).map(row => ({
    ...row, id: 'journal-' + row.id, serial_no: bank ? 'NO-' + row.id : null,
  })) : []
  return { rows, opening: state.opening[account.id] ?? 0 }
}

function journal(account: Account, book: CashBook, period?: Period, from?: string, to?: string): JournalData {
  validateRange(from, to)
  const start = period && periodDates(period).min
  const end = period && periodDates(period).max
  const rows = []
  let opening = book.opening, debit = 0, credit = 0
  for (const row of book.rows) {
    if ((to && row.date > to) || (end && row.date > end)) continue
    if ((from && row.date < from) || (start && row.date < start)) {
      opening += net(row)
      continue
    }
    debit += cents(row.debit)
    credit += cents(row.credit)
    rows.push({ ...row, balance: money(opening + debit - credit) })
  }
  return {
    account, rows, can_set_opening: !book.rows.length, opening_balance: money(opening),
    total_debit: money(debit), total_credit: money(credit), closing_balance: money(opening + debit - credit),
  }
}

function append(state: DemoState, book: CashBook, account: Account, period: Period, body: Input, bank: boolean) {
  const inputs = bank ? body.rows : [body]
  ensure(Array.isArray(inputs) && inputs.length > 0 && inputs.length <= 200, '请一次录入 1 至 200 笔流水')
  ensure(body.opening_balance == null || !book.rows.length, '仅首笔流水可以设置期初余额')
  const opening = body.opening_balance == null ? book.opening : cents(body.opening_balance)
  const entries = bookRows(state, account, period)
  const rows = [...book.rows]
  const prior = bank ? journal(account, book, period).rows : []
  const expected = new Map<string, { line: number; balance: number }>()
  for (const [i, row] of inputs.entries()) {
    ensure(row && typeof row === 'object' && typeof row.date === 'string' && !voucherDateError(period, row.date),
      '第' + (i + 1) + '行日期应在所选期间内')
    const debit = cents(row.debit ?? 0), credit = cents(row.credit ?? 0)
    ensure(debit >= 0 && credit >= 0 && !!debit !== !!credit, '借贷金额请仅填写一方且大于零')
    const summary = label(row.summary, '摘要', 500)
    const serial_no = bank && row.serial_no ? label(row.serial_no, '流水号') : null
    const counterparty = row.counterparty ? label(row.counterparty, '对方单位') : null
    if (bank) {
      ensure(!serial_no || !rows.some(r => r.serial_no === serial_no), '银行流水号重复，整批未导入')
      const similar = (r: Row) => (!serial_no || !r.serial_no) && r.date === row.date && net(r) === debit - credit
        && r.summary === summary && r.counterparty === counterparty
      const balance = row.statement_balance == null ? undefined : cents(row.statement_balance)
      if (!serial_no && balance != null && prior.some(r => similar(r) && cents(r.balance) === balance)) {
        throw new DemoError('第' + (i + 1) + '行交易及余额与已有流水重复，整批未导入', 409, 'BANK_STATEMENT_DUPLICATE')
      }
      const matches = rows.filter(similar).length
      if (matches && row.confirmed_matches !== matches) {
        throw new DemoError('第' + (i + 1) + '行与 ' + matches + ' 笔流水相似，请核对是否属于不同交易。整批未导入。',
          409, 'BANK_REVIEW_REQUIRED', { row: i + 1, matches })
      }
    }
    const linked = row.voucher_no || row.voucher_id
    const candidates = linked ? entries.filter(e => (!row.voucher_no || row.voucher_no === e.voucher_no)
      && (!row.voucher_id || row.voucher_id === e.voucher_id) && net(e) === debit - credit) : []
    const voucher = candidates[0]
    if (linked) {
      const available = candidates.length - rows.filter(r => voucher && r.voucher_id === voucher.voucher_id
        && net(r) === debit - credit).length
      ensure(available > 0, '凭证未记账、金额不符或已关联')
      if (bank) ensure(available === 1, '凭证有多条可匹配分录，请移除凭证号，导入后手动匹配', 409)
    }
    const id = crypto.randomUUID()
    if (bank && row.statement_balance != null) {
      expected.set(id, { line: i + 1, balance: cents(row.statement_balance) })
    }
    rows.push({
      id, date: row.date, summary, serial_no, counterparty,
      debit: money(debit), credit: money(credit), voucher_id: voucher?.voucher_id ?? null,
      voucher_no: voucher?.voucher_no ?? null,
    })
  }
  const last = rows.at(-1)
  const result = { opening, rows: rows.sort((a, b) => a.date.localeCompare(b.date)) }
  for (const row of journal(account, result).rows) {
    const check = expected.get(row.id)
    ensure(!check || cents(row.balance) === check.balance, '第' + check?.line + '行银行余额与日记账不符，整批未导入', 409)
  }
  return { book: result, response: bank ? { imported: inputs.length } : last }
}

function reconcile(state: DemoState, account: Account, period: Period, statement: JournalData, change?: Change) {
  const ledger = bookRows(state, account, period)
  const key = 'matches:' + account.id + ':' + period.id
  const writable = period.status === 'open'
  const { saved, result } = matchRows(
    statement.rows, ledger, state.extras[key] as SavedMatches | undefined, change, demoUser(state).display_name, writable,
  )
  const bank = sum(statement.rows, net), book = sum(ledger, net)
  const start = openingBalance(state, period, account.id)
  const response: ReconData = {
    ...result, can_edit: writable,
    bank_balance: money(bank), voucher_balance: money(book), reconciled_balance: money(book - bank),
    bank_opening: statement.opening_balance, bank_closing: statement.closing_balance,
    voucher_opening: money(start), voucher_closing: money(start + book),
    opening_difference: money(start - cents(statement.opening_balance)),
    closing_difference: money(start + book - cents(statement.closing_balance)),
  }
  if (writable) state.extras[key] = saved
  return response
}

export function cashier(state: DemoState, { method, path, params, body }: DemoRequest) {
  const get = method === 'GET' && ['/bank-journals', '/cash-journals'].includes(path)
  const reconciliation = ['/bank-reconcile', '/bank-reconcile/match', '/bank-reconcile/unmatch'].includes(path)
  const post = method === 'POST' && (reconciliation || ['/cash-journals', '/bank-journals/import'].includes(path))
  if (!get && !post) return
  const input = (body ?? {}) as Input
  const bank = path !== '/cash-journals'
  const account = getAccount(state, get ? params.account_id : input.account_id)
  if (!account.is_enabled || !account.is_cash || state.accounts.some(a => a.parent_id === account.id)) {
    throw new DemoError('请选择启用的现金或银行末级科目')
  }
  const key = (bank ? 'bank:' : 'cash:') + account.id
  const book = (state.extras[key] as CashBook | undefined) ?? initialBook(state, account, bank)
  if (get) {
    const period = params.period_id ? reportPeriod(state, params.period_id) : undefined
    return journal(account, book, period, params.date_from, params.date_to)
  }
  if (reconciliation) {
    const editing = path !== '/bank-reconcile'
    const period = editing ? openPeriod(state, input.period_id) : reportPeriod(state, input.period_id)
    const statement = journal(account, book, period)
    const result = reconcile(state, account, period, statement, editing ? {
      action: path.endsWith('/match') ? 'match' : 'unmatch',
      bank_entry_id: input.bank_entry_id, voucher_entry_id: input.voucher_entry_id,
    } : undefined)
    if (editing) {
      const updated = statement.rows.find(row => row.id === input.bank_entry_id)!
      const target = book.rows.find(row => row.id === updated.id)!
      target.voucher_id = updated.voucher_id
      target.voucher_no = updated.voucher_no
      state.extras[key] = book
    }
    return result
  }
  const period = openPeriod(state, bank ? input.period_id : params.period_id)
  const updated = append(state, book, account, period, input, bank)
  state.extras[key] = updated.book
  return updated.response
}
