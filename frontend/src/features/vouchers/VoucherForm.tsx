import { isDemo } from '@/demo/mode'
import { auxiliaryEntity, auxiliaryInput } from './auxiliary'
import { useVoucherSaved, voucherError, type CreateVoucherRequest, type Voucher, type VoucherEntry } from './useVouchers'
import { useState, useEffect, useEffectEvent, useCallback, Fragment } from 'react'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import api from '@/lib/api'
import { postWithDocumentReview } from '@/features/documents/postWithDocumentReview'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { periodDates, voucherDateError } from '@/lib/periodDates'
import { AccountPicker, type SelectedAccount } from '@/components/AccountPicker'
import { AuxPicker } from '@/components/AuxPicker'
import { fen, yuan } from '@/lib/money'
import { AmountInput, type AmountMode } from '@/components/AmountInput'
import { BalanceBar } from '@/components/BalanceBar'
import { Plus, Trash2, ArrowUpDown } from 'lucide-react'
import type { AuxTypeValue } from '@/lib/constants'

interface AuxiliaryRef {
  aux_type: string
  aux_entity_id: string
  aux_entity_name: string
}

interface EntryRow {
  id: string
  accountId: string
  accountCode?: string
  accountName?: string
  auxTypes: string[]
  summary: string
  debitAmount: string
  creditAmount: string
  auxiliaries: AuxiliaryRef[]
  tracksQuantity?: boolean
  quantity?: string | null
  price?: string | null
}

function generateRowId(): string {
  return `entry-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function emptyRow(): EntryRow {
  return {
    id: generateRowId(),
    accountId: '',
    accountCode: '',
    accountName: '',
    auxTypes: [],
    summary: '',
    debitAmount: '',
    creditAmount: '',
    auxiliaries: [],
  }
}

function existingRow(entry: VoucherEntry): EntryRow {
  return {
    id: entry.id,
    accountId: entry.account_id,
    accountCode: entry.account?.code,
    accountName: entry.account?.name,
    auxTypes: Array.from(new Set([...(entry.account?.aux_types ?? []), ...entry.auxiliaries.map((a) => a.aux_type)])),
    summary: entry.summary,
    debitAmount: Number(entry.debit_amount) ? entry.debit_amount : '',
    creditAmount: Number(entry.credit_amount) ? entry.credit_amount : '',
    tracksQuantity: entry.account?.is_quantity,
    quantity: entry.quantity,
    price: entry.price,
    auxiliaries: entry.auxiliaries.map((aux) => {
      const entity = auxiliaryEntity(aux)
      return {
        aux_type: aux.aux_type,
        aux_entity_id: entity?.id ?? '',
        aux_entity_name: entity?.name ?? '',
      }
    }),
  }
}

interface VoucherFormProps {
  editing?: Voucher
  onClose?: () => void
}

export default function VoucherForm({ editing, onClose }: VoucherFormProps) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const routeSearch = useSearch({ strict: false }) as { templateId?: string; documentId?: string }
  const search = editing ? undefined : routeSearch
  const { currentPeriod: workingPeriod, periods, isLoading: periodLoading, isError: periodError } = useCurrentPeriod()
  // Editing never moves the original voucher to the month selected in the header.
  const currentPeriod = editing ? periods.find(p => p.id === editing.period_id) : workingPeriod
  const [editedDate, setDate] = useState<string | null>(editing?.date ?? null)
  const [sourceIssueDate, setSourceIssueDate] = useState<string | null>(null)
  const [attachments, setAttachments] = useState(editing?.attachments ?? 0)
  const [entries, setEntries] = useState<EntryRow[]>(() => editing?.entries.map(existingRow) ?? [emptyRow(), emptyRow()])
  const [error, setError] = useState('')
  const [lastSummary, setLastSummary] = useState('')
  const [sourceDocumentName, setSourceDocumentName] = useState('')

  const [amountMode, setAmountMode] = useState<AmountMode>('yuan')
  const [documentTotal, setDocumentTotal] = useState<string | null>(null)

  const limits = currentPeriod && periodDates(currentPeriod)
  const date = editedDate ?? (search?.documentId ? sourceIssueDate ?? '' : limits?.defaultDate ?? '')
  const dateError = periodError ? '期间加载失败，请刷新后重试' : voucherDateError(currentPeriod, date)
  const sourcePending = !!search?.documentId && !sourceDocumentName

  // Prefill entries from a voucher template (模板生成凭证 — P6)
  useEffect(() => {
    const templateId = search?.templateId
    if (!templateId) return
    Promise.all([
      api.get(`/voucher-templates/${templateId}`),
      api.get('/accounts', { params: { page_size: 500, is_enabled: true } }),
    ])
      .then(([tRes, aRes]) => {
        const byId = new Map<string, { code: string; name: string; aux_types: string[] | null; is_quantity?: boolean }>(
          (aRes.data.accounts ?? []).map(
            (a: { id: string; code: string; name: string; aux_types: string[] | null; is_quantity?: boolean }) => [a.id, a],
          ),
        )
        const rows: EntryRow[] = (tRes.data.entries ?? []).map(
          (e: { account_id: string; summary?: string; dc_side?: string }) => {
            const acct = byId.get(e.account_id)
            return {
              ...emptyRow(),
              accountId: e.account_id,
              accountCode: acct?.code ?? '',
              accountName: acct?.name ?? '',
              auxTypes: acct?.aux_types ?? [],
              tracksQuantity: acct?.is_quantity,
              summary: e.summary ?? '',
              // Amounts intentionally left blank — the template fixes the
              // structure (accounts + direction); the user fills amounts.
            }
          },
        )
        if (rows.length > 0) {
          setEntries(rows.length >= 2 ? rows : [...rows, emptyRow()])
        }
      })
      .catch(() => setError('模板加载失败，已打开空白凭证'))
  }, [search?.templateId])

  // Prefill from an original document (原始凭证生成凭证)
  useEffect(() => {
    const documentId = search?.documentId
    if (!documentId) return
    Promise.all([
      api.get(`/original-documents/${documentId}`),
      api.get('/accounts', { params: { page_size: 500, is_enabled: true } }),
    ])
      .then(([dRes, aRes]) => {
        const doc = dRes.data as {
          file_name: string
          total_amount?: string | null
          issue_date?: string | null
          summary?: string | null
          recognized_fields?: {
            suggested_entries?: Array<{
              account_code: string
              summary: string
              debit_amount: string
              credit_amount: string
              quantity?: string | number
              price?: string | number
            }>
          } | null
        }
        setSourceDocumentName(doc.file_name)
        setDocumentTotal(doc.total_amount || null)
        setSourceIssueDate(doc.issue_date ?? null)
        setAttachments(1)

        const byCode = new Map<string, { id: string; code: string; name: string; aux_types: string[] | null; is_quantity?: boolean }>(
          (aRes.data.accounts ?? []).map(
            (a: { id: string; code: string; name: string; aux_types: string[] | null; is_quantity?: boolean }) => [a.code, a],
          ),
        )
        const rows: EntryRow[] = (doc.recognized_fields?.suggested_entries ?? []).map((e) => {
          const acct = byCode.get(e.account_code)
          const debit = fen(e.debit_amount)
          const credit = fen(e.credit_amount)
          return {
            ...emptyRow(),
            accountId: acct?.id ?? '',
            accountCode: acct?.code ?? e.account_code,
            accountName: acct?.name ?? '',
            auxTypes: acct?.aux_types ?? [],
            tracksQuantity: acct?.is_quantity,
            quantity: e.quantity == null ? undefined : String(e.quantity),
            price: e.price == null ? undefined : String(e.price),
            summary: e.summary || doc.summary || '',
            debitAmount: debit > 0n ? yuan(debit, false) : '',
            creditAmount: credit > 0n ? yuan(credit, false) : '',
          }
        })
        if (rows.length > 0) {
          setEntries(rows.length >= 2 ? rows : [...rows, emptyRow()])
        }
      })
      .catch(() => setError('原始凭证加载失败，请刷新后重试'))
  }, [search?.documentId])

  // Calculate totals
  const totalDebit = entries.reduce((sum, e) => sum + fen(e.debitAmount), 0n)
  const totalCredit = entries.reduce((sum, e) => sum + fen(e.creditAmount), 0n)
  const isBalanced = entries.length >= 2 && totalDebit === totalCredit && totalDebit > 0n

  const voucherSaved = useVoucherSaved()
  const createMutation = useMutation({
    mutationFn: async (body: CreateVoucherRequest) => {
      if (!editing && body.original_document_id) {
        return (await postWithDocumentReview<Voucher>('/vouchers', body)).data
      }
      if (!editing) return (await api.post<Voucher>('/vouchers', body)).data
      const { date, attachments, entries, submit_for_review } = body
      return (await api.put<Voucher>('/vouchers/' + editing.id, {
        date, attachments, submit_for_review,
        // Full reversals are immutable except for the date and attachments.
        entries: editing.reversed_voucher_id ? undefined : entries,
      })).data
    },
    onSuccess: (result) => {
      voucherSaved(result)
      if (search?.documentId) {
        queryClient.invalidateQueries({ queryKey: ['original-documents'] })
        queryClient.invalidateQueries({ queryKey: ['original-document', search.documentId] })
      }
      if (editing) onClose?.()
      else navigate({ to: '/vouchers/$voucherId', params: { voucherId: result.id } })
    },
    onError: (err, body) => {
      setError(voucherError(err, body.submit_for_review ? '提交审核失败，请重试。' : '保存草稿失败，请重试。'))
    },
  })

  // Handlers
  const addRow = useCallback(() => {
    setEntries((prev) => [...prev, emptyRow()])
  }, [])

  const removeRow = useCallback((rowId: string) => {
    setEntries((prev) => {
      if (prev.length <= 2) return prev // minimum 2 rows
      return prev.filter((e) => e.id !== rowId)
    })
  }, [])

  const updateRow = useCallback((rowId: string, field: keyof EntryRow, value: string) => {
    setEntries((prev) =>
      prev.map((e) => {
        if (e.id !== rowId) return e
        const updated = { ...e, [field]: value }

        // Auto-clear credit when debit entered, and vice versa
        if (field === 'debitAmount' && value && value !== '0') {
          updated.creditAmount = ''
        }
        if (field === 'creditAmount' && value && value !== '0') {
          updated.debitAmount = ''
        }

        if (field === 'summary' && value) {
          setLastSummary(value)
        }

        return updated
      }),
    )
  }, [])

  const handleAccountSelect = useCallback((rowId: string, account: SelectedAccount) => {
    setEntries((prev) =>
      prev.map((e) =>
        e.id === rowId
          ? {
              ...e,
              accountId: account.id,
              accountCode: account.code,
              accountName: account.name,
              auxTypes: account.aux_types || [],
              tracksQuantity: account.is_quantity,
              quantity: e.accountId === account.id ? e.quantity : undefined,
              price: e.accountId === account.id ? e.price : undefined,
              auxiliaries: e.accountId === account.id ? e.auxiliaries : [],
            }
          : e,
      ),
    )
  }, [])

  const duplicateRow = useCallback((rowId: string) => {
    setEntries((prev) => {
      const idx = prev.findIndex((e) => e.id === rowId)
      if (idx === -1) return prev
      const source = prev[idx]
      const dup: EntryRow = {
        ...source,
        id: generateRowId(),
        debitAmount: source.creditAmount,
        creditAmount: source.debitAmount,
        auxiliaries: [...source.auxiliaries],
      }
      const next = [...prev]
      next.splice(idx + 1, 0, dup)
      return next
    })
  }, [])

  const handleSubmit = (saveAsDraft: boolean) => {
    if (!currentPeriod || dateError || createMutation.isPending || sourcePending) return
    setError('')

    // Validate entries
    if (entries.length < 2) {
      setError('至少需要2行有效分录')
      return
    }

    if (entries.some((e) => !e.accountId)) {
      setError('请为所有分录选择科目')
      return
    }

    if (entries.some((e) => !e.summary.trim())) {
      setError('请为所有分录填写摘要')
      return
    }

    for (const [index, entry] of entries.entries()) {
      const debit = Number(entry.debitAmount)
      const credit = Number(entry.creditAmount)
      if (!Number.isFinite(debit) || !Number.isFinite(credit) || debit < 0 || credit < 0 ||
          (debit > 0) === (credit > 0)) {
        setError(`第 ${index + 1} 行请仅填写一侧正数金额`)
        return
      }
      if (entry.tracksQuantity && !editing?.reversed_voucher_id
        && !((Number(entry.quantity) > 0) && Number.isFinite(Number(entry.quantity)))) {
        setError(`第 ${index + 1} 行请填写正数数量`)
        return
      }
      const missing = entry.auxTypes.find(
        (kind) => !entry.auxiliaries.some((a) => a.aux_type === kind && a.aux_entity_id),
      )
      if (missing) {
        setError(`第 ${index + 1} 行请选择${missing}辅助核算`)
        return
      }
    }

    if (!isBalanced) {
      setError('凭证借贷不平衡，请检查金额')
      return
    }

    const body = {
      date,
      period_id: currentPeriod.id,
      submit_for_review: !saveAsDraft,
      original_document_id: search?.documentId,
      issue_date: search?.documentId ? sourceIssueDate : undefined,
      confirm_date_change: search?.documentId ? date !== sourceIssueDate : undefined,
      attachments,
      entries: entries.map((e, i) => ({
        row_number: i + 1,
        account_id: e.accountId,
        summary: e.summary.trim(),
        debit_amount: yuan(fen(e.debitAmount), false),
        credit_amount: yuan(fen(e.creditAmount), false),
        quantity: e.quantity || undefined,
        price: e.price || undefined,
        auxiliaries: e.auxiliaries.map((a) =>
          auxiliaryInput(a.aux_type as AuxTypeValue, a.aux_entity_id),
        ),
      })),
    }

    if (search?.documentId && date !== sourceIssueDate && !window.confirm(
      `票据日期为${sourceIssueDate ?? '未填写'}，拟按 ${date} 记入 ${currentPeriod.year}年${currentPeriod.month}月，确认继续？`,
    )) return
    createMutation.mutate(body)
  }

  // The shortcut always saves a draft using the latest form values.
  const saveDraft = useEffectEvent(() => handleSubmit(true))
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault()
        saveDraft()
      }
      // Ctrl+N to add row
      if (!editing?.reversed_voucher_id && !createMutation.isPending && (e.ctrlKey || e.metaKey) && e.key === 'n') {
        e.preventDefault()
        addRow()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [addRow, createMutation.isPending, editing?.reversed_voucher_id])

  if (periodLoading) {
    return (
      <div className="p-6 max-w-4xl mx-auto">
        <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">
          加载中...
        </div>
      </div>
    )
  }

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <h2 className="text-2xl font-bold mb-1">{editing ? '修改凭证 ' + editing.voucher_no : '录入凭证'}</h2>
      <p className="text-sm text-muted-foreground mb-6">
        {currentPeriod
          ? `凭证所属期间 ${currentPeriod.year}年${currentPeriod.month}月`
          : '⚠️ 当前没有打开的会计期间'}
        {sourceDocumentName && ` · 来自原始凭证「${sourceDocumentName}」 · 票据日期 ${sourceIssueDate ?? '未填写'}`}
      </p>

      {editing?.rejections?.[0] && (
        <p className="mb-4 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 whitespace-pre-wrap break-words">
          上次退回意见 · {editing.rejections[0].reviewer_name} · {editing.rejections[0].reason}
        </p>
      )}

      {error && (
        <div role="alert" className="mb-4 rounded-md bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-600">
          {error}
        </div>
      )}

      {/* Header */}
      <div className="rounded-lg border bg-card mb-4">
        <div className="p-4 flex flex-wrap items-end gap-4">
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-1">凭证日期</label>
            <input
              type="date"
              disabled={createMutation.isPending}
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className="rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
              min={limits?.min}
              max={limits?.max}
              aria-label="凭证日期"
              aria-invalid={!!dateError}
              aria-describedby={dateError ? 'voucher-date-error' : undefined}
            />
            {dateError && <p role="alert" id="voucher-date-error" className="mt-1 text-xs text-red-600">{dateError}</p>}
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-1">附单据数</label>
            <input
              type="number"
              disabled={createMutation.isPending}
              min={0}
              value={attachments}
              onChange={(e) => setAttachments(parseInt(e.target.value) || 0)}
              className="w-24 rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent text-right"
            />
          </div>
          <label className="text-xs text-muted-foreground">
            金额录入
            <select
              value={amountMode}
              onChange={(e) => setAmountMode(e.target.value as AmountMode)}
              className="mt-1 block rounded-md border bg-white px-2 py-2 text-sm text-foreground"
            >
              <option value="yuan">按元 · 1000 → 1,000.00</option>
              <option value="fen">末两位为分 · 1000 → 10.00</option>
            </select>
          </label>
          <div className="ml-auto text-xs text-muted-foreground">
            <kbd className="rounded border px-1 py-0.5 text-xs">Ctrl+N</kbd> 新增行
            {' · '}
            <kbd className="rounded border px-1 py-0.5 text-xs">Ctrl+Enter</kbd> 保存
          </div>
        </div>
      </div>

      {/* Entry table */}
      {editing?.reversed_voucher_id && (
        <p className="mb-2 text-sm text-muted-foreground">全额冲销分录不可修改，可调整凭证日期和附单据数。</p>
      )}
      <fieldset disabled={!!editing?.reversed_voucher_id || createMutation.isPending} className="min-w-0 rounded-lg border bg-card mb-4 overflow-hidden">
        <div className="overflow-auto max-h-[45vh]">
          <table className={isDemo ? 'w-full min-w-[51rem]' : 'w-full'}>
            <thead className="sticky top-0 z-10 [&_th]:bg-gray-50">
              <tr className="border-b bg-gray-50">
                <th className="w-10 px-3 py-2 text-center text-xs font-medium text-muted-foreground">#</th>
                <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">科目</th>
                <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground" style={{ minWidth: 200 }}>摘要</th>
                <th className="w-36 px-3 py-2 text-right text-xs font-medium text-muted-foreground">借方金额</th>
                <th className="w-36 px-3 py-2 text-right text-xs font-medium text-muted-foreground">贷方金额</th>
                <th className="w-20 px-3 py-2 text-center text-xs font-medium text-muted-foreground">操作</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry, idx) => (
                <Fragment key={entry.id}>
                  <tr className="border-b last:border-b-0 hover:bg-gray-50/50">
                    <td className="px-3 py-2 text-center text-sm text-muted-foreground font-mono">
                      {idx + 1}
                    </td>
                    <td className="px-1 py-1" style={{ minWidth: 220 }}>
                      <AccountPicker
                        value={entry.accountId}
                        onChange={(account) => handleAccountSelect(entry.id, account)}
                        placeholder={entry.accountName ? [entry.accountCode, entry.accountName].join(' ') : '选择科目...'}
                      />
                    </td>
                    <td className="px-1 py-1">
                      <input
                        type="text"
                        value={entry.summary}
                        onChange={(e) => updateRow(entry.id, 'summary', e.target.value)}
                        placeholder={lastSummary || '请输入摘要'}
                        className="w-full rounded border px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-accent"
                      />
                      {entry.tracksQuantity ? (
                        <div className="mt-1 flex gap-2 text-xs">
                          {(['quantity', 'price'] as const).map((field) => (
                            <label key={field} className="min-w-0">
                              {field === 'quantity' ? '数量' : '单价（可选）'}
                              <input
                                type="text"
                                inputMode="decimal"
                                aria-label={`第 ${idx + 1} 行${field === 'quantity' ? '数量' : '单价'}`}
                                value={entry[field] ?? ''}
                                onChange={(e) => updateRow(entry.id, field, e.target.value)}
                                className="mt-0.5 w-full rounded border px-2 py-1.5 text-right tabular-nums"
                              />
                            </label>
                          ))}
                        </div>
                      ) : (entry.quantity != null || entry.price != null) && (
                        <p className="text-xs text-muted-foreground">数量 {entry.quantity ?? '—'} · 单价 {entry.price ?? '—'}</p>
                      )}
                    </td>
                    <td className="px-1 py-1">
                      <AmountInput
                        mode={amountMode}
                        aria-label={`第 ${idx + 1} 行借方金额`}
                        value={entry.debitAmount}
                        onChange={(v) => updateRow(entry.id, 'debitAmount', v)}
                        placeholder="0.00"
                        disabled={!!entry.creditAmount && parseFloat(entry.creditAmount) > 0}
                      />
                    </td>
                    <td className="px-1 py-1">
                      <AmountInput
                        mode={amountMode}
                        aria-label={`第 ${idx + 1} 行贷方金额`}
                        value={entry.creditAmount}
                        onChange={(v) => updateRow(entry.id, 'creditAmount', v)}
                        placeholder="0.00"
                        disabled={!!entry.debitAmount && parseFloat(entry.debitAmount) > 0}
                      />
                    </td>
                    <td className="px-1 py-1">
                      <div className="flex items-center justify-center gap-0.5">
                        <button
                          type="button"
                          onClick={() => duplicateRow(entry.id)}
                          className="p-1 rounded hover:bg-gray-200 text-muted-foreground hover:text-foreground"
                          title="复制并取反"
                        >
                          <ArrowUpDown size={14} />
                        </button>
                        <button
                          type="button"
                          onClick={() => removeRow(entry.id)}
                          disabled={entries.length <= 2}
                          className="p-1 rounded hover:bg-red-100 text-muted-foreground hover:text-red-600 disabled:opacity-30 disabled:cursor-not-allowed"
                          title="删除行"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                  {/* Auxiliary核算 row */}
                  {entry.accountId && entry.auxTypes.length > 0 && (
                    <tr key={`${entry.id}-aux`}>
                      <td />
                      <td colSpan={5} className="px-3 py-1.5">
                        <div className="flex flex-wrap gap-2">
                          <span className="text-xs text-muted-foreground self-center">辅助核算:</span>
                          {entry.auxTypes.map((auxType) => {
                            const existingAux = entry.auxiliaries.find((a) => a.aux_type === auxType)
                            return (
                              <div key={auxType} className="flex items-center gap-1">
                                <span className="text-xs font-medium text-muted-foreground min-w-[32px]">
                                  {auxType}
                                </span>
                                <AuxPicker
                                  auxType={auxType as AuxTypeValue}
                                  value={existingAux?.aux_entity_id || ''}
                                  onChange={(entityId, entityName) => {
                                    setEntries((prev) =>
                                      prev.map((e) => {
                                        if (e.id !== entry.id) return e
                                        const otherAux = e.auxiliaries.filter(
                                          (a) => a.aux_type !== auxType,
                                        )
                                        return {
                                          ...e,
                                          auxiliaries: [
                                            ...otherAux,
                                            {
                                              aux_type: auxType,
                                              aux_entity_id: entityId,
                                              aux_entity_name: entityName,
                                            },
                                          ],
                                        }
                                      }),
                                    )
                                  }}
                                  className="w-48"
                                />
                              </div>
                            )
                          })}
                        </div>
                      </td>
                      <td />
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>

        {/* Add row button */}
        <div className="border-t px-3 py-2">
          <button
            type="button"
            onClick={addRow}
            className="flex items-center gap-1 text-sm text-accent hover:text-accent/80"
          >
            <Plus size={16} />
            添加分录行
          </button>
        </div>
      </fieldset>

      {/* Balance bar */}
      <div className="mb-4">
        <BalanceBar totalDebit={totalDebit} totalCredit={totalCredit} documentTotal={documentTotal} />
      </div>

      {/* Action buttons */}
      <div className={isDemo ? 'flex flex-wrap items-center justify-between gap-3' : 'flex items-center justify-between'}>
        <button
          type="button"
          disabled={createMutation.isPending}
          onClick={() => onClose ? onClose() : navigate({ to: '/vouchers' })}
          className="rounded-md border px-4 py-2 text-sm text-muted-foreground hover:bg-gray-50"
        >
          取消
        </button>
        <div className="flex gap-3">
          <button
            type="button"
            onClick={() => handleSubmit(true)}
            disabled={createMutation.isPending || !!dateError || sourcePending}
            className="rounded-md border border-accent px-6 py-2 text-sm text-accent font-medium hover:bg-accent/5 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {createMutation.isPending && !createMutation.variables?.submit_for_review ? '保存中...' : '保存草稿'}
          </button>
          <button
            type="button"
            onClick={() => handleSubmit(false)}
            disabled={createMutation.isPending || !isBalanced || !!dateError || sourcePending}
            className="rounded-md bg-accent px-6 py-2 text-sm text-white font-medium hover:bg-accent/90 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {createMutation.isPending && createMutation.variables?.submit_for_review ? '提交中...' : editing?.rejections?.length ? '重新提交审核' : '提交审核'}
          </button>
        </div>
      </div>
    </div>
  )
}
