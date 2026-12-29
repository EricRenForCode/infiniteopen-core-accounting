import type { AuxTypeValue } from '@/lib/constants'
import { fen } from '@/lib/money'

export interface OpeningDetail {
  original_date: string | null
  opening_debit: string
  opening_credit: string
  quantity: string | null
  auxiliaries: Partial<Record<AuxTypeValue, string>>
}

export interface OpeningDimensions {
  aux_types?: AuxTypeValue[]
  auxiliary_labels?: Record<string, string>
  is_quantity?: boolean
  quantity_unit?: string | null
  details?: OpeningDetail[]
  opening_warning?: string | null
}

export const netOf = (lines: OpeningDetail[]) =>
  lines.reduce((amount, line) => amount + fen(line.opening_debit) - fen(line.opening_credit), 0n)

export function detailIssue(row: OpeningDimensions, lines: OpeningDetail[], amount: bigint, start: string) {
  const types = row.aux_types ?? []
  if (!row.is_quantity && !types.length) return ''
  if (!lines.length && amount) return '请补齐期初明细'
  for (const [i, line] of lines.entries()) {
    const prefix = '明细第 ' + (i + 1) + ' 行'
    if (types.some(type => !line.auxiliaries[type])) return prefix + '请选择辅助档案'
    if (types.length && !line.original_date) return prefix + '请填写原始业务日期'
    if (line.original_date && line.original_date >= start) return prefix + '业务日期必须早于 ' + start
    if (row.is_quantity && (!line.quantity || !/^\d{1,14}(?:\.\d{1,4})?$/.test(line.quantity) || !/[1-9]/.test(line.quantity))) {
      return prefix + '数量须为正数，最多 14 位整数和 4 位小数'
    }
    if (!!fen(line.opening_debit) === !!fen(line.opening_credit)) return prefix + '请填写一侧金额'
  }
  return netOf(lines) === amount ? '' : '明细净额与科目余额不符'
}
