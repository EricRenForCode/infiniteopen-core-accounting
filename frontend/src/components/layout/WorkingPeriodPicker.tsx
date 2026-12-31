import { useEffect, useId, useRef, useState } from 'react'
import { Calendar, ChevronDown, X } from 'lucide-react'
import { cn, formatPeriod } from '@/lib/utils'
import type { Period } from '@/types/period'
import { PeriodYearOptions } from './PeriodYearOptions'

interface Props {
  periods: Period[]
  current: Period
  onSelect: (id: string) => void
}

export function WorkingPeriodPicker({ periods, current, onSelect }: Props) {
  // Browsing years must never change the posting month until a month is chosen.
  const [year, setYear] = useState<number | null>(null)
  const open = year !== null
  const panelId = useId()
  const container = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const yearSelect = useRef<HTMLSelectElement>(null)
  const months = new Map(periods.filter(p => p.year === year).map(p => [p.month, p]))

  function close() {
    setYear(null)
    trigger.current?.focus()
  }

  useEffect(() => {
    if (!open) return
    yearSelect.current?.focus()

    function outside(event: PointerEvent) {
      if (!container.current?.contains(event.target as Node)) setYear(null)
    }
    function escape(event: KeyboardEvent) {
      if (event.key === 'Escape') close()
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [open])

  return (
    <div
      ref={container}
      className="shrink-0 md:relative"
      onBlur={event => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setYear(null)
      }}
    >
      <button
        ref={trigger}
        type="button"
        aria-haspopup="dialog"
        aria-controls={open ? panelId : undefined}
        aria-expanded={open}
        onClick={() => setYear(open ? null : current.year)}
        className="flex min-h-9 items-center gap-1 rounded-md border bg-gray-50 px-1.5 text-xs hover:bg-gray-100 aria-expanded:bg-blue-50 sm:gap-2 sm:px-3 sm:text-sm"
      >
        <Calendar size={14} className="hidden text-muted-foreground sm:block" />
        <span className="max-lg:sr-only text-muted-foreground">工作期间</span>
        <span className="font-medium">{formatPeriod(current.year, current.month)}</span>
        <span className={current.status === 'closed' ? 'text-muted-foreground' : 'text-emerald-700'}>
          {current.status === 'closed' ? '已结账' : '未结账'}
        </span>
        <ChevronDown size={14} />
      </button>
      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label="切换工作期间"
          className="absolute right-2 top-full z-40 max-h-[calc(100dvh-8rem)] w-80 max-w-[calc(100vw-1rem)] overflow-y-auto rounded-lg border bg-white p-3 shadow-lg md:right-0 md:mt-2"
        >
          <div className="mb-3 flex items-center justify-between">
            <label className="flex items-center gap-2 text-sm font-medium">
              工作年度
              <select
                ref={yearSelect}
                value={year}
                onChange={event => setYear(Number(event.target.value))}
                className="rounded-md border bg-white px-2 py-1.5"
              >
                <PeriodYearOptions periods={periods} />
              </select>
            </label>
            <button type="button" aria-label="关闭期间选择" onClick={close} className="rounded p-2 hover:bg-gray-100">
              <X size={16} />
            </button>
          </div>
          <div className="grid grid-cols-3 gap-2">
            {Array.from({ length: 12 }, (_, i) => {
              const period = months.get(i + 1)
              const active = current.id === period?.id
              return (
                <button
                  type="button"
                  key={i}
                  disabled={!period}
                  aria-pressed={active}
                  className={cn(
                    'flex flex-col items-center rounded-md border py-1.5 text-sm font-medium',
                    active ? 'border-accent bg-accent/10 text-accent' : 'enabled:hover:bg-gray-50',
                    !period && 'bg-gray-50 text-gray-400',
                  )}
                  onClick={() => {
                    if (!period) return
                    onSelect(period.id)
                    close()
                  }}
                >
                  {i + 1}月
                  <span className={cn('text-xs font-normal', period && (period.status === 'open' ? 'text-emerald-700' : 'text-muted-foreground'))}>
                    {!period ? '无期间' : period.status === 'closed' ? '已结账' : '未结账'}
                  </span>
                </button>
              )
            })}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">选择月份将同步切换制单、账簿和结账期间。</p>
        </div>
      )}
    </div>
  )
}
