import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { isDemo } from '@/demo/mode'
import { FilePreview } from '../documents/DocumentDetail'
import { fieldNames, labels, type BatchItem, type Choices, type Entry, type Fields, type Patch } from './batch'
import type { Catalog } from './catalog'
import {
  AccountField,
  AuxFields,
  ChoiceFields,
  EntryList,
  Panel,
  button,
  input,
  link,
  primary,
  warning,
} from './Fields'

const emptyLine = (summary = ''): Entry => ({
  account_code: '',
  summary,
  debit_amount: '0.00',
  credit_amount: '0.00',
})

function Lines({ entries, set, catalog }: { entries: Entry[]; set: (e: Entry[]) => void; catalog: Catalog }) {
  return (
    <div className="space-y-3">
      {entries.map((entry, i) => {
        const update = (patch: Partial<Entry>) =>
          set(entries.map((e, index) => (i === index ? { ...e, ...patch } : e)))
        const account = catalog.accounts.find((a) => a.code === entry.account_code)
        return (
          <div key={i} className="space-y-2 rounded-lg border bg-slate-50 p-3">
            <div className="flex items-center justify-between">
              <strong>第 {i + 1} 行</strong>
              {entries.length > 2 && (
                <button className={link} onClick={() => set(entries.filter((_, n) => n !== i))}>
                  移除
                </button>
              )}
            </div>
            <AccountField
              catalog={catalog}
              label="科目"
              value={entry.account_code}
              onChange={(v) => update({ account_code: v, auxiliaries: [], quantity: null, price: null })}
            />
            <label>
              摘要
              <input
                className={input}
                maxLength={200}
                value={entry.summary}
                onChange={(e) => update({ summary: e.target.value })}
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label>
                借方金额
                <input
                  className={input}
                  inputMode="decimal"
                  value={entry.debit_amount}
                  onChange={(e) => update({ debit_amount: e.target.value })}
                />
              </label>
              <label>
                贷方金额
                <input
                  className={input}
                  inputMode="decimal"
                  value={entry.credit_amount}
                  onChange={(e) => update({ credit_amount: e.target.value })}
                />
              </label>
              {account?.is_quantity && (
                <>
                  <label>
                    数量
                    <input
                      className={input}
                      value={entry.quantity ?? ''}
                      onChange={(e) => update({ quantity: e.target.value || null })}
                    />
                  </label>
                  <label>
                    单价
                    <input
                      className={input}
                      value={entry.price ?? ''}
                      onChange={(e) => update({ price: e.target.value || null })}
                    />
                  </label>
                </>
              )}
            </div>
            <AuxFields
              kinds={account?.aux_types ?? []}
              rows={entry.auxiliaries}
              change={(auxiliaries) => update({ auxiliaries })}
            />
          </div>
        )
      })}
      <button className={button} onClick={() => set([...entries, emptyLine()])}>
        添加分录
      </button>
    </div>
  )
}

export function Review({
  item,
  catalog,
  busy,
  error,
  editable,
  close,
  save,
}: {
  item: BatchItem
  catalog: Catalog
  busy: boolean
  error: string
  editable: boolean
  close: () => void
  save: (body: Patch) => void
}) {
  const { fields: original, decision: d, evidence, version } = item
  const [fields, setFields] = useState<Fields>({ ...original })
  const [choices, setChoices] = useState<Choices>({
    debit_code: d.debit_code,
    credit_code: d.credit_code,
    template_id: d.template_id,
    auxiliaries: d.auxiliaries,
  })
  const [manual, setManual] = useState(!!d.manual_entries)
  const [entries, setEntries] = useState(
    item.entries.length ? item.entries : [emptyLine(original.summary), emptyLine(original.summary)],
  )
  const [reason, setReason] = useState('')
  const [distinct, setDistinct] = useState(false)
  const [dateConfirmed, setDateConfirmed] = useState(!!fields.confirm_date_change)
  const [checkedEntries, setCheckedEntries] = useState(false)
  const failed =
    item.status === 'failed' && !item.issues.some((i) => ['OCR_UNAVAILABLE', 'OCR_EMPTY'].includes(i.code))
  const archived = ['excluded', 'deferred'].includes(item.status)
  const blocked = item.status === 'generated' || d.upload_excluded || !editable
  const canEdit = !blocked && !archived && !failed
  const needsDate = !!fields.voucher_date && fields.issue_date !== fields.voucher_date
  const suggestion = evidence.recommendation
  const media = isDemo ? 'image/svg+xml' : /\.pdf$/i.test(item.file_name) ? 'application/pdf' : 'image/jpeg'

  function saveEdits() {
    const selection = manual
      ? {}
      : {
          template_id: choices.template_id ?? (d.template_id ? null : undefined),
          debit_code: choices.debit_code ?? (d.debit_code ? null : undefined),
          credit_code: choices.credit_code ?? (d.credit_code ? null : undefined),
          auxiliaries: choices.auxiliaries,
        }
    save({
      version,
      action: 'edit',
      fields: { ...fields, ...selection, confirm_date_change: needsDate && dateConfirmed },
      ...(manual ? { entries } : d.manual_entries ? { entries: [] } : {}),
      ...(distinct && { confirm_duplicate: true, reason }),
      ...(checkedEntries && { confirm_entries: true }),
    })
  }

  return (
    <Panel wide title={'核对票据 · ' + item.file_name} busy={busy} error={error} onClose={close}>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <div className="min-w-0 lg:sticky lg:top-20">
          {item.document_id && (
            <FilePreview doc={{ id: item.document_id, file_name: item.file_name, content_type: media }} />
          )}
          {item.document_id && (
            <Link
              to="/original-documents/$documentId"
              params={{ documentId: item.document_id }}
              className={link + ' mt-2 inline-block'}
            >
              打开原始凭证
            </Link>
          )}
        </div>
        <div className="min-w-0 space-y-4">
          {item.error && <p className={warning}>{item.error}</p>}
          {!!item.issues.length && (
            <div className={warning}>
              {item.issues.map((issue, index) => (
                <div key={index}>
                  {issue.message}
                  {issue.matches?.map((m, k) => (
                    <div key={k} className="my-1 flex flex-wrap gap-2 text-sm">
                      {m.reason} {m.invoice_no}
                      {m.document_id && (
                        <Link
                          className={link}
                          to="/original-documents/$documentId"
                          params={{ documentId: m.document_id }}
                        >
                          {m.file_name || '对比票据'}
                        </Link>
                      )}
                      {m.voucher_id && (
                        <Link className={link} to="/vouchers/$voucherId" params={{ voucherId: m.voucher_id }}>
                          {m.voucher_no || '关联凭证'}
                        </Link>
                      )}
                    </div>
                  ))}
                </div>
              ))}
              {canEdit && item.issues.some((i) => i.code === 'DUPLICATE' && !i.blocked) && (
                <label className="mt-1 flex gap-2">
                  <input type="checkbox" checked={distinct} onChange={(e) => setDistinct(e.target.checked)} />
                  已核实属于不同业务，请在下方说明依据
                </label>
              )}
            </div>
          )}
          {d.reason && <p>处理原因 {d.reason}</p>}
          {!failed && (
            <fieldset disabled={!canEdit || isDemo} className="grid min-w-0 grid-cols-2 gap-3">
              {fieldNames.map((k) => {
                const info = evidence.ocr_fields?.[k]
                return (
                  <label key={k} className="min-w-0">
                    {labels[k]}
                    <input
                      className={input}
                      type={k === 'issue_date' ? 'date' : 'text'}
                      maxLength={200}
                      value={fields[k] ?? ''}
                      onChange={(e) => {
                        const value = e.target.value
                        setCheckedEntries(false)
                        if (k === 'issue_date') setDateConfirmed(false)
                        setFields({
                          ...fields,
                          [k]: value,
                          ...(k === 'issue_date' &&
                            fields.voucher_date === fields.issue_date && { voucher_date: value }),
                        })
                      }}
                    />
                    {info?.raw && (
                      <span className="mt-1 block break-all text-xs text-muted-foreground">
                        原值 {info.raw}
                        {info.score && ' · ' + info.score}
                      </span>
                    )}
                  </label>
                )
              })}
              <label>
                凭证日期
                <input
                  className={input}
                  type="date"
                  value={fields.voucher_date ?? fields.issue_date ?? ''}
                  onChange={(e) => {
                    setFields({ ...fields, voucher_date: e.target.value })
                    setDateConfirmed(false)
                    setCheckedEntries(false)
                  }}
                />
              </label>
              {needsDate && (
                <label className="col-span-2 flex gap-2">
                  <input
                    type="checkbox"
                    checked={dateConfirmed}
                    onChange={(e) => setDateConfirmed(e.target.checked)}
                  />
                  已核实凭证日期与开票日期不同
                </label>
              )}
            </fieldset>
          )}
          {suggestion?.basis && (
            <p className="rounded-md bg-blue-50 p-3 text-blue-900">
              候选 {suggestion.debit_code} {suggestion.basis}
              {suggestion.voucher_id && (
                <Link className={link} to="/vouchers/$voucherId" params={{ voucherId: suggestion.voucher_id }}>
                  {' '}
                  查看历史凭证
                </Link>
              )}
            </p>
          )}
          {evidence.basis && <p>分录依据 {evidence.basis}</p>}
          {canEdit && !isDemo && (
            <label className="flex gap-2">
              <input type="checkbox" checked={manual} onChange={(e) => setManual(e.target.checked)} />
              手工编辑分录，替代自动匹配
            </label>
          )}
          {manual && canEdit ? (
            <Lines entries={entries} set={setEntries} catalog={catalog} />
          ) : (
            <>
              {canEdit && <ChoiceFields catalog={catalog} value={choices} onChange={setChoices} />}
              <EntryList entries={item.entries} catalog={catalog} />
            </>
          )}
          {canEdit && item.issues.some((i) => i.code === 'ENTRIES_STALE') && (
            <label className="flex gap-2">
              <input
                type="checkbox"
                checked={checkedEntries}
                onChange={(e) => setCheckedEntries(e.target.checked)}
              />
              已按最新票面重新核对分录、金额和用途
            </label>
          )}
          {!blocked && !archived && (
            <label className="block">
              处理说明（暂缓、排除或确认非重复时必填）
              <input
                className={input}
                value={reason}
                maxLength={500}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
          )}
          {!blocked && (
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              {archived ? (
                <button className={button} onClick={() => save({ version, action: 'restore' })}>
                  恢复核对
                </button>
              ) : (
                <>
                  <button
                    className={button}
                    disabled={!reason.trim()}
                    onClick={() => save({ version, action: 'defer', reason })}
                  >
                    暂缓
                  </button>
                  <button
                    className={button}
                    disabled={!reason.trim()}
                    onClick={() => save({ version, action: 'exclude', reason })}
                  >
                    排除本票
                  </button>
                  {canEdit && (
                    <button
                      className={primary}
                      disabled={(distinct && !reason.trim()) || (needsDate && !dateConfirmed)}
                      onClick={saveEdits}
                    >
                      已核对，保存并继续
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </Panel>
  )
}
