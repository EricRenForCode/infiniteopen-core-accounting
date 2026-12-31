import type { Period } from '@/types/period'

interface Props {
  periods: Period[]
  shortcutYear?: number
}

/** List calendar gaps explicitly. The previous year always means year - 1. */
export function PeriodYearOptions({ periods, shortcutYear }: Props) {
  const years = new Set(periods.map(p => p.year))
  if (!years.size) return null

  function option(year: number, label = '') {
    const missing = !years.has(year)
    return (
      <option key={year} value={year} disabled={missing}>
        {label}{year}年{missing ? '（无会计期间）' : ''}
      </option>
    )
  }

  const others = []
  for (let year = Math.max(...years), first = Math.min(...years); year >= first; year--) {
    if (shortcutYear !== undefined && (year === shortcutYear || year === shortcutYear - 1)) continue
    others.push(option(year))
  }
  if (shortcutYear === undefined) return <>{others}</>
  return (
    <>
      {option(shortcutYear, '工作年度 · ')}
      {option(shortcutYear - 1, '上年 · ')}
      {others.length > 0 && <optgroup label="自选年度">{others}</optgroup>}
    </>
  )
}
