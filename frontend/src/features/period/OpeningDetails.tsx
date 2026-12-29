import { AmountInput } from '@/components/AmountInput'
import { AuxPicker } from '@/components/AuxPicker'
import { netOf, type OpeningDetail, type OpeningDimensions } from './openingValidation'
import { fen, yuan } from '@/lib/money'

interface Props {
  row: OpeningDimensions
  lines: OpeningDetail[]
  editable: boolean
  amount: bigint
  start: string
  onChange: (lines: OpeningDetail[]) => void
  onApply: (net: bigint) => void
}

export function OpeningDetails({ row, lines, editable, amount, onChange, onApply, start }: Props) {
  const types = row.aux_types ?? []
  const net = netOf(lines)
  const change = (index: number, patch: Partial<OpeningDetail>) =>
    onChange(lines.map((line, i) => i === index ? { ...line, ...patch } : line))
  const suggest = !lines.length ? amount : 0n
  const lastDay = new Date(Date.parse(start) - 86400000).toISOString().slice(0, 10)

  return (
    <div className="space-y-3 rounded-lg border bg-muted/20 p-3">
      {types.length > 0 && <p className="text-xs text-muted-foreground">按档案和原始业务日期逐笔填写，用于辅助账和账龄核对。日期应早于 {start}。</p>}
      {lines.map((line, i) => (
        <fieldset key={i} disabled={!editable} className="flex flex-wrap items-end gap-2 rounded-md border bg-white px-3 pb-3 pt-1 text-xs">
          <legend className="text-muted-foreground">明细 {i + 1}</legend>
          {types.map(type => (
            <div key={type} className="min-w-36 flex-1 space-y-1">
              <span>{type}</span>
              {editable ? (
                <>
                  <AuxPicker auxType={type} value={line.auxiliaries[type]}
                    onChange={id => change(i, { auxiliaries: { ...line.auxiliaries, [type]: id } })} />
                  {row.auxiliary_labels?.[line.auxiliaries[type] ?? '']?.endsWith('（已停用）') &&
                    <p className="text-amber-800">{row.auxiliary_labels[line.auxiliaries[type] ?? '']}</p>}
                </>
              ) : (
                <p className="break-all">{row.auxiliary_labels?.[line.auxiliaries[type] ?? ''] ?? line.auxiliaries[type]}</p>
              )}
            </div>
          ))}
          {!!types.length && <label className="grid gap-1">原始业务日期
            <input className="rounded-md border p-2" type="date" max={lastDay} value={line.original_date ?? ''}
              onChange={e => change(i, { original_date: e.target.value || null })} />
          </label>}
          {row.is_quantity && <label className="grid w-32 gap-1">数量{row.quantity_unit && '（' + row.quantity_unit + '）'}
            <input className="min-w-0 rounded-md border p-2 text-right font-mono" inputMode="decimal"
              value={line.quantity ?? ''} onChange={e => change(i, { quantity: e.target.value.trim() || null })} />
          </label>}
          {(['opening_debit', 'opening_credit'] as const).map(side => {
            const other = side === 'opening_debit' ? 'opening_credit' : 'opening_debit'
            return <label key={side} className="grid w-32 gap-1">
              {side === 'opening_debit' ? '明细借方' : '明细贷方'}
              <AmountInput value={line[side]} disabled={!editable}
                onChange={v => change(i, { [side]: v, [other]: fen(v) ? '' : line[other] })} />
            </label>
          })}
          {editable && <button type="button" className="p-2 text-red-700" onClick={() => onChange(lines.filter((_, j) => j !== i))}>移除明细</button>}
        </fieldset>
      ))}
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        {editable && <button type="button" className="text-accent" onClick={() => onChange([...lines, {
          original_date: null, quantity: null, auxiliaries: {},
          opening_debit: suggest > 0n ? yuan(suggest, false) : '',
          opening_credit: suggest < 0n ? yuan(-suggest, false) : '',
        }])}>＋ 添加明细</button>}
        <span>明细净额&emsp;{net < 0n ? '贷 ' : net > 0n ? '借 ' : ''}{yuan(net < 0n ? -net : net)} 元</span>
        {editable && net !== amount && <button type="button" className="rounded-md border bg-white px-3 py-1 text-accent"
          onClick={() => onApply(net)}>将明细净额填入科目</button>}
      </div>
    </div>
  )
}
