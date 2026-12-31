import { fen, yuan } from '@/lib/money'

// A missing or invalid amount is not evidence for zero or for a balanced statement.
export function cents(value?: string) {
  if (value == null) return
  const decimal = String(value).replace(/(\.\d{2})0+$/, '$1')
  if (/^-?\d+(?:\.\d{1,2})?$/.test(decimal)) return fen(decimal)
}

export function formatCents(value?: bigint) {
  return value === undefined ? '—' : yuan(value)
}
