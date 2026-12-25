import type { Period } from '@/types/period'

/** Local civil dates, including the last day of leap months. */
export function periodDates(period: Period) {
  const { year, month } = period
  const prefix = year + '-' + String(month).padStart(2, '0') + '-'
  const min = prefix + '01'
  const max = prefix + new Date(year, month, 0).getDate()
  const today = new Date()
  const defaultDate = today.getFullYear() === year && today.getMonth() + 1 === month
    ? prefix + String(today.getDate()).padStart(2, '0') : min
  return { min, max, defaultDate }
}

export function voucherDateError(period: Period | undefined, date: string) {
  if (!period) return '请先选择工作期间'
  if (period.status !== 'open') return '所选期间已结账，请切换至开放期间'
  const { min, max } = periodDates(period)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date < min || date > max) {
    return `请选择 ${min} 至 ${max} 之间的凭证日期`
  }
  return ''
}
