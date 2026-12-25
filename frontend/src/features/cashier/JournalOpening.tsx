import type { JournalData } from './journal'

interface Props {
  data?: JournalData
  label: string
  value: string
  onChange: (value: string) => void
  disabled: boolean
}

export default function JournalOpening({ data, label, value, onChange, disabled }: Props) {
  if (!data?.can_set_opening) return null
  return (
    <label className="block text-sm">
      {label}（首笔可填）
      <input type="number" step="0.01" aria-label={label} disabled={disabled}
        value={value} onChange={event => onChange(event.target.value)}
        placeholder={data.opening_balance} className="mt-1 w-full rounded-md border px-3 py-2 font-mono" />
      <span className="mt-1 block text-xs text-muted-foreground">
        留空沿用启账期初 {data.opening_balance} 元。请核对实际余额，贷方填负数，确认后沿用。
      </span>
    </label>
  )
}
