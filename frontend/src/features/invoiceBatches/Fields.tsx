import { useEffect, useId, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { AuxType, type AuxTypeValue } from '@/lib/constants'
import { auxiliaryInput, type AuxiliaryInput } from '../vouchers/auxiliary'
import { currency, type Choices, type Entry, type Template } from './batch'
import { useEntities, type Catalog } from './catalog'

export const input =
  'mt-1 block w-full min-w-0 rounded-md border bg-white px-2.5 py-2 text-sm text-foreground focus:outline-accent'
export const button =
  'inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-2 font-medium text-sm border bg-white text-primary hover:bg-slate-50 disabled:pointer-events-none disabled:opacity-50'
export const primary =
  'inline-flex items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:pointer-events-none disabled:opacity-50'
export const warning =
  'rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-relaxed text-amber-900'
export const link = 'text-blue-700 hover:underline disabled:text-muted-foreground'

export function Panel({
  title,
  onClose,
  busy,
  children,
  wide = false,
  error,
}: {
  title: string
  onClose: () => void
  busy: boolean
  children: ReactNode
  wide?: boolean
  error?: string
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) onClose()
      }}
      className={
        'm-auto max-h-[92vh] w-[96vw] overflow-auto rounded-xl bg-card text-foreground shadow-xl backdrop:bg-slate-900/45 ' +
        (wide ? 'max-w-6xl' : 'max-w-3xl')
      }
    >
      <header className="sticky top-0 z-10 border-b bg-card px-5 py-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="min-w-0 truncate text-lg font-semibold" id={id} title={title}>
            {title}
          </h3>
          <button aria-label="关闭" className="rounded p-1 hover:bg-slate-100" onClick={onClose} disabled={busy}>
            <X size={20} />
          </button>
        </div>
        {error && (
          <p role="alert" className="mt-2 text-rose-700">
            {error}
          </p>
        )}
      </header>
      <fieldset disabled={busy} className="min-w-0 space-y-4 p-5">
        {children}
      </fieldset>
    </dialog>
  )
}

export function AccountField({
  catalog,
  label,
  value,
  onChange,
  empty = '请选择',
}: {
  catalog: Catalog
  label: string
  value?: string
  onChange: (code: string) => void
  empty?: string
}) {
  return (
    <label className="min-w-0 text-sm">
      {label}
      <select className={input} value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        <option value="">{empty}</option>
        {value && !catalog.accounts.some((a) => a.code === value) && (
          <option value={value}>{value} · 请核实</option>
        )}
        {catalog.accounts.map((a) => (
          <option key={a.id} value={a.code}>
            {a.code} {a.name}
          </option>
        ))}
      </select>
    </label>
  )
}

export function TemplateField({
  templates,
  value,
  onChange,
}: {
  templates: Template[]
  value?: string
  onChange: (id: string) => void
}) {
  return (
    <label className="min-w-0 text-sm">
      凭证模板
      <select className={input} value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        <option value="">不指定</option>
        {templates.map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
      </select>
    </label>
  )
}

function entityId(kind: AuxTypeValue, rows: AuxiliaryInput[]) {
  const row = rows.find((a) => a.aux_type === kind)
  return row && (row.department_id || row.individual_id || row.counterparty_id || row.project_id)
}

function AuxField({
  kind,
  rows,
  change,
}: {
  kind: AuxTypeValue
  rows: AuxiliaryInput[]
  change?: (rows: AuxiliaryInput[]) => void
}) {
  const { data = [], isError } = useEntities(kind)
  const value = entityId(kind, rows)
  if (!change)
    return (
      <span>
        {kind} · {data.find((row) => row.id === value)?.name ?? value}
      </span>
    )
  return (
    <label className="min-w-0 text-sm">
      {kind}
      <select
        className={input}
        value={value ?? ''}
        onChange={(e) => {
          const next = rows.filter((a) => a.aux_type !== kind)
          if (e.target.value) next.push(auxiliaryInput(kind, e.target.value))
          change(next)
        }}
      >
        <option value="">{isError ? '加载失败，请刷新' : '未指定'}</option>
        {data.map((a) => (
          <option key={a.id} value={a.id}>
            {a.code} {a.name}
          </option>
        ))}
      </select>
    </label>
  )
}

export function AuxFields({
  rows = [],
  change,
  kinds = Object.values(AuxType),
}: {
  rows?: AuxiliaryInput[]
  change: (rows: AuxiliaryInput[]) => void
  kinds?: AuxTypeValue[]
}) {
  return (
    <div className="grid grid-cols-2 gap-2">
      {kinds.map((k) => (
        <AuxField key={k} kind={k} rows={rows} change={change} />
      ))}
    </div>
  )
}

export function ChoiceFields({
  catalog,
  value,
  onChange,
  upload = false,
}: {
  catalog: Catalog
  value: Choices
  onChange: (choices: Choices) => void
  upload?: boolean
}) {
  return (
    <div className="space-y-2">
      <div className="grid gap-3 sm:grid-cols-2">
        <AccountField
          catalog={catalog}
          label="结算科目（贷方）"
          value={value.credit_code}
          onChange={(v) => onChange({ ...value, credit_code: v || undefined })}
          empty="混合或未确定"
        />
        <TemplateField
          templates={catalog.templates.filter((t) => t.entries.length === 2)}
          value={value.template_id}
          onChange={(v) => onChange({ ...value, template_id: v || undefined, debit_code: undefined })}
        />
        {!upload && (
          <AccountField
            catalog={catalog}
            label="费用科目（借方）"
            value={value.debit_code}
            onChange={(v) => onChange({ ...value, debit_code: v || undefined, template_id: undefined })}
          />
        )}
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        指定费用科目或两行模板时，按价税合计制单。需拆分税额时请使用企业规则或逐票编辑分录。
      </p>
      <details open={!!value.auxiliaries?.length}>
        <summary className="cursor-pointer text-sm text-blue-700">辅助核算（借方）</summary>
        <AuxFields rows={value.auxiliaries} change={(v) => onChange({ ...value, auxiliaries: v })} />
      </details>
    </div>
  )
}

export function EntryList({ entries, catalog }: { entries: Entry[]; catalog: Catalog }) {
  if (!entries.length) return <p className="text-sm text-muted-foreground">补充业务信息后重新匹配分录</p>
  return (
    <div className="space-y-1 divide-y rounded-md border bg-white px-3 text-sm">
      {entries.map((e, i) => {
        const debit = !/^0(?:\.0+)?$/.test(e.debit_amount)
        return (
          <div key={i} className="py-2">
            <div className="flex flex-wrap justify-between gap-1">
              <span>
                {debit ? '借' : '贷'} {e.account_code}{' '}
                {e.account_name ?? catalog.accounts.find((a) => a.code === e.account_code)?.name}
              </span>
              <span className="amount">{currency(debit ? e.debit_amount : e.credit_amount)}</span>
            </div>
            <div className="flex flex-wrap gap-2 break-all text-xs text-muted-foreground">
              {e.summary}
              {e.quantity && (
                <span>
                  数量 {e.quantity} 单价 {e.price ?? '—'}
                </span>
              )}
              {e.auxiliaries?.map((a) =>
                a.name ? (
                  <span key={a.aux_type}>
                    {a.aux_type} · {a.code} {a.name}
                  </span>
                ) : (
                  <AuxField key={a.aux_type} kind={a.aux_type} rows={[a]} />
                ),
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
