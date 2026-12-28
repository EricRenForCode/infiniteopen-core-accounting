import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, RotateCcw } from 'lucide-react'
import api from '@/lib/api'
import { isDemo } from '@/demo/mode'
import {
  currency,
  errorText,
  isException,
  itemLabels,
  path,
  totals,
  type Batch,
  type BatchItem,
  type Choices,
  type Patch,
  type Preview,
} from './batch'
import type { Catalog } from './catalog'
import { ChoiceFields, EntryList, Panel, button, input, link, primary, warning } from './Fields'
import { Review } from './Review'

interface Props {
  batch: Batch
  catalog: Catalog
  period: string
  canWrite: boolean
  refresh: () => Promise<unknown>
  update: (batch: Batch) => void
}

function Confirm({
  preview,
  period,
  catalog,
  canWrite,
  busy,
  error,
  cancel,
  confirm,
  batch,
}: Props & {
  preview: Preview
  busy: boolean
  error: string
  cancel: () => void
  confirm: () => void
}) {
  const dates = preview.items.map((i) => i.voucher_date).sort()
  const names = new Map(
    preview.items.flatMap((i) => i.entries.map((e) => [e.account_code, e.account_name] as const)),
  )
  const ids = new Set(preview.items.map((i) => i.item_id))
  const rest = batch.items.filter((i) => !ids.has(i.id))
  return (
    <Panel title={'确认制单 · ' + period} onClose={cancel} busy={busy} error={error}>
      <p>
        本次将生成 <b className="text-lg text-blue-700">{preview.items.length}</b> 张凭证草稿，凭证日期 {dates[0]}
        {dates.at(-1) !== dates[0] && ' 至 ' + dates.at(-1)}。
      </p>
      <div className="grid gap-3 rounded-lg bg-slate-50 p-4 sm:grid-cols-3">
        {(
          [
            ['价税合计', preview.total_amount],
            ['借方合计', preview.total_debit],
            ['贷方合计', preview.total_credit],
          ] as const
        ).map(([label, value]) => (
          <div key={label}>
            {label}
            <p className="amount mt-1 break-all font-semibold">{currency(value)}</p>
          </div>
        ))}
      </div>
      <div className="overflow-auto">
        <table className="w-full text-right text-sm">
          <thead className="text-muted-foreground">
            <tr>
              <th className="text-left">科目汇总</th>
              <th>借方</th>
              <th>贷方</th>
            </tr>
          </thead>
          <tbody>
            {totals(preview).map(([code, v]) => (
              <tr key={code} className="border-b">
                <td className="py-2 text-left">
                  {code} {names.get(code) ?? catalog.accounts.find((a) => a.code === code)?.name}
                </td>
                <td className="amount">{currency(v.debit)}</td>
                <td className="amount">{currency(v.credit)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details>
        <summary className={link + ' cursor-pointer'}>查看 {preview.items.length} 张草稿明细</summary>
        {preview.items.map((i) => (
          <div className="mt-3" key={i.item_id}>
            <p className="mb-1 break-all">
              {i.file_name} · {i.voucher_date} · {currency(i.total_amount)}
            </p>
            <p className="mb-2 text-xs text-muted-foreground">
              {i.invoice_no} {i.issue_date && i.issue_date !== i.voucher_date && ' · 开票日期 ' + i.issue_date}{' '}
              {i.basis}
            </p>
            <EntryList catalog={catalog} entries={i.entries} />
          </div>
        ))}
      </details>
      {!!rest.length && (
        <details className="rounded-md bg-amber-50 p-3">
          <summary className="cursor-pointer font-medium text-amber-900">
            本次未选 {rest.length} 张{' '}
            {['review', 'deferred', 'excluded', 'generated', 'ready'].map((status) => {
              const n = rest.filter((i) => i.status === status).length
              return n ? ' · ' + itemLabels[status as keyof typeof itemLabels] + ' ' + n + ' 张' : ''
            })}
          </summary>
          {rest.map((i) => (
            <p className="mt-2 break-all" key={i.id}>
              {i.file_name} · {itemLabels[i.status]} {i.decision.reason}
            </p>
          ))}
        </details>
      )}
      <p className="text-sm text-muted-foreground">
        预览有效至 {new Date(preview.expires_at).toLocaleString()}。仅生成草稿，后续仍需提交、审核和记账。
      </p>
      {!canWrite && <p className={warning}>管理员暂未开启批量写入，目前仅可预览。</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <button className={button} onClick={cancel}>
          返回核对
        </button>
        <button className={primary} disabled={!canWrite || busy} onClick={confirm}>
          {busy ? '正在提交…' : (isDemo ? '模拟确认生成 ' : '确认生成 ') + preview.items.length + ' 张凭证草稿'}
        </button>
      </div>
    </Panel>
  )
}

export default function Workbench(props: Props) {
  const { batch, catalog, update, refresh } = props
  const [review, setReview] = useState<BatchItem>()
  const [apply, setApply] = useState<BatchItem[]>()
  const [choices, setChoices] = useState<Choices>({})
  const [checked, setChecked] = useState<string[]>([])
  const [preview, setPreview] = useState<{ data: Preview; key: string }>()
  const [tab, setTab] = useState<string>()
  const [reason, setReason] = useState('')
  const queryClient = useQueryClient()
  const url = path + '/' + batch.id
  const { items } = batch
  const failed = items.filter((i) => i.status === 'failed')
  const retryable = failed.filter((i) => !Object.keys(i.decision).length && i.document_id)
  const ready = items.filter((i) => i.status === 'ready')
  const exceptions = items.filter(isException)
  const filters: Record<string, BatchItem[]> = {
    需核对: exceptions,
    待确认: ready,
    已排除: items.filter((i) => i.status === 'excluded'),
    暂缓: items.filter((i) => i.status === 'deferred'),
    已生成: items.filter((i) => i.status === 'generated'),
    全部: items,
  }
  const active =
    tab === '已生成' && !filters.已生成.length && exceptions.length
      ? '需核对'
      : (tab ??
        (exceptions.length ? '需核对' : ready.length ? '待确认' : filters.已生成.length ? '已生成' : '全部'))
  const issueTypes = Array.from(new Set(exceptions.flatMap((i) => i.issues.map((issue) => issue.message))))
  const visible = filters[active].filter((i) => !reason || i.issues.some((issue) => issue.message === reason))
  const editable = ['review', 'completed'].includes(batch.status)
  const selectable = editable ? visible.filter((i) => ['ready', 'review'].includes(i.status)) : []
  const selected = selectable.filter((i) => checked.includes(i.id))
  const forPreview = selected.length ? selected.filter((i) => i.status === 'ready') : ready

  const action = useMutation({ mutationFn: (fn: () => Promise<void>) => fn(), retry: false })
  const busy = action.isPending
  const error = action.error ? errorText(action.error) : ''
  function clear() {
    setReview(undefined)
    setApply(undefined)
    setPreview(undefined)
    setChecked([])
    setChoices({})
    setReason('')
    action.reset()
  }
  function save(patch: Patch) {
    if (!review) return
    action.mutate(async () => {
      const { data } = await api.patch<Batch>(url + '/items/' + review.id, patch, { timeout: 60000 })
      update(data)
      const previous = review.id
      clear()
      setTab(undefined)
      const remaining = data.items.filter(isException)
      if (isException(review) && remaining.length) {
        setReview(remaining.find((i) => i.id === previous) ?? remaining[0])
      }
    })
  }
  function applyGroup() {
    if (!apply) return
    action.mutate(async () => {
      const { data } = await api.post<Batch>(
        url + '/apply',
        { ...choices, items: apply.map(({ id, version }) => ({ id, version })) },
        { timeout: 60000 },
      )
      update(data)
      clear()
      setTab(undefined)
    })
  }
  function prepare() {
    action.mutate(async () => {
      const { data } = await api.post<Preview>(
        url + '/preview',
        { item_ids: forPreview.map((i) => i.id) },
        { timeout: 60000 },
      )
      setPreview({ data, key: data.id })
    })
  }
  function confirm() {
    if (!preview || !props.canWrite || busy) return
    action.mutate(async () => {
      await api.post(
        url + '/confirm',
        { confirmation_id: preview.data.id, idempotency_key: preview.key },
        { timeout: 60000 },
      )
      clear()
      setTab('已生成')
      await refresh()
      await queryClient.invalidateQueries({ queryKey: ['vouchers'] })
    })
  }

  return (
    <section className="rounded-xl border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b p-4">
        <div className="flex flex-wrap gap-1">
          {Object.entries(filters).map(([name, rows]) => (
            <button
              key={name}
              aria-pressed={name === active}
              onClick={() => {
                clear()
                setTab(name)
              }}
              disabled={busy}
              className={
                'rounded-md px-3 py-2 text-sm font-medium ' +
                (name === active ? 'bg-blue-50 text-blue-800' : 'text-muted-foreground hover:bg-slate-50')
              }
            >
              {name} <span className="tabular-nums">{rows.length}</span>
            </button>
          ))}
        </div>
        {editable && ready.length > 0 && (
          <button
            className={primary}
            onClick={prepare}
            disabled={
              busy ||
              !!failed.length ||
              !forPreview.length ||
              (!!selected.length && forPreview.length !== selected.length)
            }
          >
            预览 {forPreview.length} 张凭证草稿
          </button>
        )}
      </div>
      <div className="space-y-3 px-4 py-3">
        {!!failed.length && editable && (
          <div className={warning}>
            {failed.length} 张识别失败。请先重试、核对或明确暂缓，避免遗漏查重。
            {!!retryable.length && (
              <button
                className={button + ' ml-3'}
                disabled={busy}
                onClick={() =>
                  action.mutate(async () => {
                    update((await api.post<Batch>(url + '/retry', { item_ids: retryable.map((i) => i.id) })).data)
                    clear()
                  })
                }
              >
                <RotateCcw size={15} />
                重试失败项
              </button>
            )}
          </div>
        )}
        {active === '需核对' && !!issueTypes.length && (
          <div className="flex flex-wrap items-end justify-between gap-3">
            <label className="min-w-0">
              按问题筛选
              <select
                className={input + ' max-w-md'}
                value={reason}
                disabled={busy}
                onChange={(e) => {
                  setReason(e.target.value)
                  setChecked([])
                }}
              >
                <option value="">全部异常</option>
                {issueTypes.map((m) => (
                  <option key={m} value={m}>
                    {m}（{exceptions.filter((i) => i.issues.some((j) => j.message === m)).length}）
                  </option>
                ))}
              </select>
            </label>
            <button disabled={busy || !visible.length} className={button} onClick={() => setReview(visible[0])}>
              继续核对 <ChevronRight size={15} />
            </button>
          </div>
        )}
        {!!selectable.length && (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                disabled={busy}
                checked={selected.length === selectable.length}
                onChange={(e) => setChecked(e.target.checked ? selectable.map((i) => i.id) : [])}
              />
              全选本组可编辑票据
            </label>
            <button className={button} disabled={busy || !selected.length} onClick={() => setApply(selected)}>
              批量补充（{selected.length}）
            </button>
            <span className="text-xs text-muted-foreground">未勾选时预览全部待确认票据</span>
          </div>
        )}
        {error && !review && !apply && !preview && (
          <p className={warning} role="alert">
            {error}
          </p>
        )}
      </div>
      <div className="@container">
        <table className="block w-full text-left text-sm @3xl:table">
          <thead className="hidden border-y bg-slate-50 text-muted-foreground @3xl:table-header-group">
            <tr>
              <th className="pl-4 py-2">文件 / 发票号</th>
              <th>销售方 / 项目</th>
              <th className="pr-5 text-right">价税合计</th>
              <th>状态与处理依据</th>
              <th className="break-all text-right @3xl:pr-4">操作</th>
            </tr>
          </thead>
          <tbody className="block border-t @3xl:table-row-group @3xl:border-t-0">
            {visible.map((i) => (
              <tr
                key={i.id}
                className="grid grid-cols-2 items-center gap-2 border-b p-4 last:border-0 hover:bg-slate-50 @3xl:table-row @3xl:p-0"
              >
                <td className="min-w-0 @3xl:max-w-52 @3xl:px-4 @3xl:py-3">
                  <div className="flex items-center gap-3">
                    {selectable.includes(i) && (
                      <input
                        aria-label={'选择 ' + i.file_name}
                        type="checkbox"
                        checked={checked.includes(i.id)}
                        disabled={busy}
                        onChange={(e) =>
                          setChecked(e.target.checked ? [...checked, i.id] : checked.filter((id) => id !== i.id))
                        }
                      />
                    )}
                    <div className="min-w-0">
                      <p className="truncate font-medium" title={i.file_name}>
                        {i.file_name}
                      </p>
                      <span className="text-xs text-muted-foreground">{i.fields.invoice_no || '待核实'}</span>
                    </div>
                  </div>
                </td>
                <td className="col-span-2 flex flex-wrap gap-1.5 break-all text-muted-foreground @3xl:table-cell @3xl:max-w-48 @3xl:pr-3 @3xl:text-foreground">
                  {i.fields.counterparty_name || '—'}
                  <p className="text-xs text-muted-foreground">{i.fields.summary}</p>
                </td>
                <td className="amount col-start-2 row-start-1 break-all text-right @3xl:pr-5">
                  {currency(i.fields.total_amount)}
                </td>
                <td className="min-w-0 @3xl:max-w-64 @3xl:py-3 @3xl:pr-3">
                  <span
                    className={
                      isException(i)
                        ? 'text-amber-700'
                        : i.status === 'ready'
                          ? 'text-emerald-700'
                          : 'text-muted-foreground'
                    }
                  >
                    {itemLabels[i.status]}
                  </span>
                  <p className="break-all text-xs leading-relaxed text-muted-foreground">
                    {i.error || i.decision.reason || i.issues[0]?.message || i.evidence.basis}
                    {i.issues.length > 1 && ' 等 ' + i.issues.length + ' 项'}
                  </p>
                </td>
                <td className="break-all text-right @3xl:pr-4">
                  {i.voucher_id ? (
                    <Link className={link} to="/vouchers/$voucherId" params={{ voucherId: i.voucher_id }}>
                      {i.voucher_no || '查看草稿'}
                    </Link>
                  ) : (
                    <button
                      disabled={busy}
                      className={link + ' rounded-md px-3 py-2 max-md:bg-blue-50'}
                      onClick={() => setReview(i)}
                    >
                      {isException(i) && editable ? '核对' : '查看'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!visible.length && <p className="p-8 text-center text-muted-foreground">当前分组暂无票据</p>}
      </div>
      {review && (
        <Review
          key={review.id + ':' + review.version}
          item={review}
          catalog={catalog}
          editable={editable}
          close={clear}
          save={save}
          busy={busy}
          error={error}
        />
      )}
      {apply && (
        <Panel title={'批量补充 · ' + apply.length + ' 张'} onClose={clear} error={error} busy={busy}>
          <ChoiceFields catalog={catalog} value={choices} onChange={setChoices} />
          <p className={warning}>以下票据将使用相同的业务信息。不会覆盖已有的人工分录，冲突时请单独核对。</p>
          <ul className="max-h-48 divide-y overflow-auto">
            {apply.map((i) => (
              <li key={i.id} className="py-2">
                {i.file_name} · {i.fields.counterparty_name} · {i.fields.summary} ·{' '}
                {currency(i.fields.total_amount)}
              </li>
            ))}
          </ul>
          <button
            disabled={
              !choices.debit_code && !choices.credit_code && !choices.template_id && !choices.auxiliaries?.length
            }
            className={primary}
            onClick={applyGroup}
          >
            应用到选中的 {apply.length} 张
          </button>
        </Panel>
      )}
      {preview && (
        <Confirm {...props} preview={preview.data} busy={busy} error={error} confirm={confirm} cancel={clear} />
      )}
    </section>
  )
}
