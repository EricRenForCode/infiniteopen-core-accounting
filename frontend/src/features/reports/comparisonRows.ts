import type { BalanceSheetItem, BalanceSheetSection } from '@/types/report'

type Match<T> = { id: string; a?: T; b?: T }
type Section = Match<BalanceSheetSection> & { items: Match<BalanceSheetItem>[] }

// Include rows unique to either period, but never collapse duplicate identities.
function pair<T>(current: T[], previous: T[], key: (row: T) => string): Match<T>[] | undefined {
  const a = new Map(current.map(row => [key(row), row]))
  const b = new Map(previous.map(row => [key(row), row]))
  if (a.size !== current.length || b.size !== previous.length) return
  return [...new Set([...a.keys(), ...b.keys()])].map(id => ({ id, a: a.get(id), b: b.get(id) }))
}

export function comparisonRows(current: BalanceSheetSection[], previous: BalanceSheetSection[]) {
  const sections = pair(current, previous, section => section.label)
  if (!sections) return
  const rows: Section[] = []
  for (const section of sections) {
    const items = pair(section.a?.items ?? [], section.b?.items ?? [],
      item => item.code ? 'code:' + item.code : 'name:' + item.name)
    if (!items) return
    rows.push({ ...section, items })
  }
  return rows
}
