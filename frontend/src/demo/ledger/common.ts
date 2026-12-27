import { DemoError, type DemoRequest, type DemoState } from '../contract'

export function ensure(condition: unknown, message: string, status = 400): asserts condition {
  if (!condition) throw new DemoError(message, status)
}

export function find<T extends { id: string }>(list: T[], id: string, title: string): T {
  const item = list.find(row => row.id === id)
  ensure(item, title + '不存在', 404)
  return item
}

export function openPeriod(state: DemoState, id: string) {
  const period = find(state.periods, id, '会计期间')
  ensure(period.status === 'open', '会计期间已结账', 409)
  return period
}

export function checkDate(date: string, periodId: string) {
  ensure(typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date) &&
    date.slice(0, 7) === periodId && Number.isFinite(Date.parse(date)) &&
    new Date(date).toISOString().slice(0, 10) === date, '凭证日期应为会计期间内的有效日期')
}

export function page<T>(items: T[], params: DemoRequest['params']) {
  const page = Math.max(1, Math.floor(Number(params.page) || 1))
  const size = Math.min(500, Math.max(1, Math.floor(Number(params.page_size) || 20)))
  return {
    items: items.slice((page - 1) * size, page * size), page, page_size: size,
    total: items.length, pages: Math.ceil(items.length / size),
  }
}

export function matches(search: string | undefined, ...fields: (string | null | undefined)[]) {
  return !search || fields.some(value => value?.toLowerCase().includes(search.toLowerCase().trim()))
}

export function label(value: unknown, title: string, limit = 100) {
  ensure(typeof value === 'string' && value.trim() && value.trim().length <= limit,
    title + '应为 1 至 ' + limit + ' 个字符')
  return value.trim()
}
