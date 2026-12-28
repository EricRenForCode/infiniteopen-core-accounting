import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { FileSpreadsheet } from 'lucide-react'
import type { Period } from '@/types/period'
import api from '@/lib/api'
import { fen } from '@/lib/money'
import { isDemo } from '@/demo/mode'
import { parseBankStatement, statementMonth, type BankStatement } from './bankStatement'
import BankStatementPreview from './BankStatementPreview'
import JournalOpening from './JournalOpening'
import { journalError, type JournalData } from './journal'

interface Props {
  accountId: string
  period: Period
  data?: JournalData
  loading: boolean
  onPeriod: (period: Period) => void
  onClose: (imported?: number) => void
}

const template = 'data:text/csv;charset=utf-8,' + encodeURIComponent('\ufeff日期,摘要,收入,支出,对方户名,流水号\r\n')

export default function BankImportDialog({ accountId, period, data, loading, onPeriod, onClose }: Props) {
  const queryClient = useQueryClient()
  const [statement, setStatement] = useState<BankStatement>()
  const [completed, setCompleted] = useState<string[]>([])
  const [input, setInput] = useState('')
  const [opening, setOpening] = useState('')
  const [parseError, setParseError] = useState('')
  const [reading, setReading] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current!
    if (node.showModal) node.showModal()
    else node.open = true
    return () => node.close?.()
  }, [])

  const batch = useMemo(() => statement && statementMonth(statement, period.year, period.month),
    [statement, period.year, period.month])
  const imported = batch && completed.includes(batch.key)
  const openingBalance = data?.can_set_opening ? batch?.opening ?? opening : undefined
  const importMut = useMutation({
    mutationFn: (rows: unknown[]) => api.post('/bank-journals/import', {
      account_id: accountId, period_id: period.id, rows,
      ...(openingBalance ? { opening_balance: openingBalance } : {}),
    }),
    onSuccess: ({ data: result }) => {
      queryClient.invalidateQueries({ queryKey: ['bank-journals'] })
      queryClient.invalidateQueries({ queryKey: ['period-check'] })
      if (statement && batch && statement.months.length > 1) {
        setCompleted(prev => [...prev, batch.key])
      } else {
        onClose(result.imported)
      }
    },
  })
  const busy = reading || importMut.isPending
  const issue = isAxiosError(importMut.error) ? importMut.error.response?.data?.error : undefined
  const review: { row: number; matches: number } | undefined =
    issue?.code === 'BANK_REVIEW_REQUIRED' ? issue.detail : undefined
  const tooMany = isDemo && batch && batch.rows.length > 200
  const canSubmit = !busy && period.status === 'open' && !imported && !tooMany &&
    (batch ? batch.rows.length > 0 && !!data && !loading : !!input.trim())

  async function chooseFile(file?: File) {
    importMut.reset()
    setParseError('')
    setStatement(undefined)
    setOpening('')
    setInput('')
    setCompleted([])
    if (!file) return
    setReading(true)
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('文件超过 5 MB，请拆分后再导入。')
      setStatement(await parseBankStatement(await file.arrayBuffer(), file.name))
    } catch (error) {
      setParseError(error instanceof Error ? error.message : '读取文件失败，请检查文件格式。')
    } finally {
      setReading(false)
    }
  }

  function handleImport() {
    if (!canSubmit) return
    if (review && importMut.variables) {
      importMut.mutate(importMut.variables.map((row, index) =>
        index === review.row - 1 ? { ...(row as object), confirmed_matches: review.matches } : row,
      ))
    } else if (batch) {
      importMut.mutate(batch.rows)
    } else {
      try {
        const rows = JSON.parse(input)
        setParseError('')
        importMut.mutate(Array.isArray(rows) ? rows : [rows])
      } catch {
        setParseError('请检查 JSON 格式')
      }
    }
  }

  return (
    <dialog ref={dialog} aria-label="导入银行流水"
      className="m-auto w-[min(48rem,95vw)] rounded-xl border bg-card p-0 text-foreground shadow-xl backdrop:bg-black/40"
      onCancel={event => { event.preventDefault(); if (!busy) onClose() }}>
      <div className="max-h-[92dvh] space-y-4 overflow-y-auto p-4 sm:p-6">
        <div>
          <h3 className="text-lg font-bold">导入银行流水</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            {data?.account && `${data.account.code} ${data.account.name} · `}{period.year} 年 {period.month} 月
          </p>
        </div>
        <div className="space-y-2 rounded-lg border border-dashed bg-slate-50 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <label htmlFor="bank-statement" className="flex items-center gap-2 font-medium">
              <FileSpreadsheet size={17} />工行对账单或通用收支表
            </label>
            <a className="text-accent underline" download="银行流水模板.csv" href={template}>下载 CSV 模板</a>
          </div>
          <input type="file" id="bank-statement" aria-label="银行流水文件" disabled={busy} accept=".csv,.xlsx"
            onChange={event => chooseFile(event.target.files?.[0])}
            className="w-full text-sm file:mr-3 file:rounded-md file:border file:bg-white file:px-3 file:py-2" />
          <p className="text-xs leading-5 text-muted-foreground">
            支持 CSV（UTF-8、GB18030）和 Excel（.xlsx），单个文件不超过 5 MB。通用模板必填日期、摘要、收入或支出，流水号请按文本保存。
            文件在本机解析，确认后只导入所选月流水，不会生成记账凭证。
          </p>
        </div>
        {reading && <p role="status" className="text-sm">正在读取文件…</p>}
        {statement && batch && (
          <BankStatementPreview key={batch.key} statement={statement} batch={batch} completed={completed}
            existing={imported ? undefined : data?.rows} review={review?.row} disabled={busy} onPeriod={next => {
              importMut.reset()
              setOpening('')
              onPeriod(next)
            }} />
        )}
        {imported && batch && <p role="status" className="text-sm text-green-700">
          {batch.key} 已导入 {batch.rows.length} 条流水。{completed.length < (statement?.months.length ?? 0) && '可切换到其他开放月份继续导入。'}
        </p>}
        {!reading && !imported && (!batch || !!batch.rows.length) && (
          batch?.opening !== undefined ? data?.can_set_opening ? (
            <div className="space-y-1 text-sm">
              <p>首次导入，将使用本月首笔前余额 {batch.opening} 元作为期初，请与银行对账单核实。</p>
              {fen(batch.opening) !== fen(data.opening_balance) && (
                <p className="text-amber-800">与系统启账期初 {data.opening_balance} 元不同，请核对导入月份、首笔收付方向及未达账项。</p>
              )}
            </div>
          ) : (
            <p className="text-sm">已有流水时沿用原期初，请核对银行对账单和日记账余额。</p>
          ) : (
            <JournalOpening data={data} label="银行对账单期初" disabled={busy}
              value={opening} onChange={value => { importMut.reset(); setOpening(value) }} />
          )
        )}
        {!statement && !reading && (
          <details className="text-sm">
            <summary className="cursor-pointer text-accent">或粘贴 JSON 流水</summary>
            <p className="my-2 text-xs text-muted-foreground">借方为收款，贷方为付款。可填 counterparty、serial_no 和企业凭证号 voucher_no。</p>
            <textarea aria-label="流水 JSON" rows={5} value={input} disabled={busy} onChange={e => {
              importMut.reset()
              setParseError('')
              setInput(e.target.value)
            }}
              placeholder={'[{"date":"YYYY-MM-DD","summary":"收款","debit":"100.00"}]'}
              className="w-full rounded-md border px-3 py-2 font-mono text-sm" />
          </details>
        )}
        {batch && !loading && !data && <p role="alert" className="text-sm text-red-700">无法读取银行日记账，请关闭后重试。</p>}
        {tooMany && <p role="alert" className="text-sm text-red-700">体验版每次最多导入 200 笔，请拆分后再导入。</p>}
        {(parseError || importMut.isError) && <p role="alert" className="text-sm text-red-700">{parseError || journalError(importMut.error)}</p>}
        <p className="text-xs text-muted-foreground">同一账户的流水号不能重复。无流水号时请核对相似交易，任一行有误整批不导入。</p>
        <div className="flex flex-wrap justify-end gap-3">
          <button disabled={busy} onClick={() => onClose()} className="rounded-md border px-4 py-2 text-sm">{completed.length ? '关闭' : '取消'}</button>
          <button disabled={!canSubmit} onClick={handleImport} className="rounded-md bg-accent px-4 py-2 text-sm text-white disabled:opacity-50">
            {review ? `已核实第${review.row}行为不同交易，继续导入` : importMut.isPending ? '导入中…' : '确认导入'}
          </button>
        </div>
      </div>
    </dialog>
  )
}
