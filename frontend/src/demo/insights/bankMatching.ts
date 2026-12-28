import type { JournalRow } from '@/features/cashier/journal'
import type { Change, Matched, MatchEvent, Pair } from '@/features/cashier/reconciliation'
import { cents, money } from '../ledger/balances'
import { ensure } from '../ledger/common'

type Entry = Pick<JournalRow, 'id' | 'date' | 'debit' | 'credit' | 'summary'> & {
  voucher_id: string
  voucher_no: string
  row_number: number
}

export type SavedMatches = {
  pairs: Array<Pair & { source: Matched['source'] }>
  blockedBank: string[]
  blockedEntries: string[]
  history: MatchEvent[]
}

export function net(row: Pick<JournalRow, 'debit' | 'credit'>) {
  return cents(row.debit) - cents(row.credit)
}

function movement(row: Entry | JournalRow) {
  const value = net(row)
  return { date: row.date, amount: money(Math.abs(value)), direction: value > 0 ? 'debit' as const : 'credit' as const }
}

// Index each item under all seven dates it could match. A null bucket has
// multiple candidates. Build both indices before consuming either side.
function candidateIndex<T extends Entry | JournalRow>(items: T[]) {
  const index = new Map<string, T | null>()
  for (const item of items) {
    const day = Date.parse(item.date) / 86_400_000
    const value = net(item)
    for (let offset = -3; offset <= 3; offset++) {
      const key = value + ':' + (day + offset)
      index.set(key, index.has(key) ? null : item)
    }
  }
  return (item: Entry | JournalRow) => index.get(net(item) + ':' + Date.parse(item.date) / 86_400_000)
}

export function matchRows(
  bank: JournalRow[], ledger: Entry[], previous: SavedMatches | undefined,
  change: Change | undefined, operator: string, writable: boolean,
) {
  const old = new Map(previous?.pairs.map(p => [p.bank_entry_id, p]))
  const blockedBank = new Set(previous?.blockedBank)
  const blockedEntries = new Set(previous?.blockedEntries)
  const pairs = new Map<string, Matched>()
  const used = new Set<string>()
  const reserved = new Set<string>()
  function link(row: JournalRow, entry: Entry, source: Matched['source']) {
    ensure(!pairs.has(row.id) && !used.has(entry.id) && net(row) === net(entry), '流水或分录已匹配，请重新对账', 409)
    used.add(entry.id)
    pairs.set(row.id, {
      bank_entry_id: row.id, voucher_entry_id: entry.id, ...movement(row), source,
      serial_no: row.serial_no, counterparty: row.counterparty, description: row.summary,
      voucher_date: entry.date, voucher_no: entry.voucher_no, voucher_summary: entry.summary, row_number: entry.row_number,
    })
  }

  // The journal rows are copies. Only save the changed voucher reference if
  // the entire operation succeeds, and never alter the ledger itself.
  if (change) {
    const row = bank.find(b => b.id === change.bank_entry_id)
    const entry = ledger.find(e => e.id === change.voucher_entry_id)
    ensure(row && entry && net(row) === net(entry), '请选择本期本科目同方向、同金额的已记账分录', 409)
    if (change.action === 'unmatch') {
      ensure(old.get(row.id)?.voucher_entry_id === entry.id, '匹配已变更，请重新对账', 409)
      blockedBank.add(row.id)
      blockedEntries.add(entry.id)
      row.voucher_id = row.voucher_no = null
    } else {
      ensure(!old.has(row.id) && !previous?.pairs.some(pair => pair.voucher_entry_id === entry.id),
        '流水或分录已匹配，请重新对账', 409)
      const claimed = bank.some(b => b.voucher_id === entry.voucher_id && net(b) === net(entry) && !old.has(b.id))
      ensure((row.voucher_id ?? null) === (claimed ? entry.voucher_id : null), '请先核对历史流水指定的凭证分录', 409)
      link(row, entry, 'manual')
      blockedBank.delete(row.id)
      blockedEntries.delete(entry.id)
      row.voucher_id = entry.voucher_id
      row.voucher_no = entry.voucher_no
    }
  }

  // Reserve previously confirmed line numbers before allocating import links.
  for (const row of bank) {
    const prior = old.get(row.id)
    if (!row.voucher_id || !prior || prior.source === 'auto') continue
    const entry = ledger.find(e => e.id === prior.voucher_entry_id && e.voucher_id === row.voucher_id)
    if (entry) link(row, entry, prior.source)
  }
  for (const row of bank) {
    if (!row.voucher_id || pairs.has(row.id)) continue
    const entries = ledger.filter(e => !used.has(e.id) && e.voucher_id === row.voucher_id && net(e) === net(row))
    ensure(entries.length, '流水指定的凭证分录不可用，请核对', 409)
    if (entries.length === 1) link(row, entries[0], 'import')
    else entries.forEach(e => reserved.add(e.id))
  }
  const free = bank.filter(row => !row.voucher_id && !pairs.has(row.id) && !blockedBank.has(row.id))
  const forRow = candidateIndex(ledger.filter(e => !reserved.has(e.id) && !used.has(e.id) && !blockedEntries.has(e.id)))
  const forEntry = candidateIndex(free)
  for (const row of free) {
    const candidate = forRow(row)
    if (candidate && forEntry(candidate)?.id === row.id) link(row, candidate, 'auto')
  }

  const matched = bank.flatMap(row => pairs.get(row.id) ?? [])
  const history = [...(previous?.history ?? [])]
  if (writable) {
    const created_at = new Date().toISOString()
    for (const prior of old.values()) {
      if (pairs.get(prior.bank_entry_id)?.voucher_entry_id === prior.voucher_entry_id) continue
      const event = previous?.history.find(h => h.bank_entry_id === prior.bank_entry_id && h.action === 'match')
      if (event) history.unshift({
        ...event, action: 'unmatch', operator, created_at,
        release_reason: change?.action === 'unmatch' && change.bank_entry_id === prior.bank_entry_id ? 'manual' : 'refresh',
      })
    }
    for (const pair of matched) {
      if (old.get(pair.bank_entry_id)?.voucher_entry_id !== pair.voucher_entry_id) {
        history.unshift({ ...pair, action: 'match', operator, created_at })
      }
    }
  }
  return {
    saved: {
      pairs: matched.map(({ bank_entry_id, voucher_entry_id, source }) => ({ bank_entry_id, voucher_entry_id, source })),
      blockedBank: [...blockedBank], blockedEntries: [...blockedEntries], history,
    },
    result: {
      matched, history,
      bank_only: bank.filter(row => !pairs.has(row.id)).map(row => ({
        ...row, ...movement(row), reserved_voucher_id: row.voucher_id,
        ambiguous: !!row.voucher_id || (!blockedBank.has(row.id) && forRow(row) !== undefined), auto_blocked: blockedBank.has(row.id),
      })),
      voucher_only: ledger.filter(e => !used.has(e.id)).map(e => ({
        ...e, ...movement(e), reserved_voucher_id: reserved.has(e.id) ? e.voucher_id : null,
        ambiguous: reserved.has(e.id) || (!blockedEntries.has(e.id) && forEntry(e) !== undefined), auto_blocked: blockedEntries.has(e.id),
      })),
    },
  }
}
