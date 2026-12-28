import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ChevronRight, Files, RefreshCw, Settings2, UploadCloud, X } from 'lucide-react'
import api from '@/lib/api'
import { formatPeriod } from '@/lib/utils'
import { isDemo } from '@/demo/mode'
import { useUserStore } from '@/stores/userStore'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { batchLabels, batchRoute, errorText, path, type Batch, type Choices } from './batch'
import { readRetry, useCapabilities, useCatalog, type Catalog } from './catalog'
import { button, primary, warning, input, link, ChoiceFields } from './Fields'
import { accepted, fileError, manifest, uploadFiles } from './upload'
import { Rules } from './Rules'
import Workbench from './Workbench'

function Start({
  catalog,
  create,
  busy,
}: {
  catalog: Catalog
  create: (id: string, c: Choices, f: File[]) => void
  busy: boolean
}) {
  const { periods, currentPeriod, isError } = useCurrentPeriod()
  const open = periods.filter((p) => p.status === 'open' && (!isDemo || p.id === '2026-06'))
  const [chosen, setChosen] = useState('')
  const periodId = open.find((p) => p.id === (isDemo ? '2026-06' : chosen || currentPeriod?.id))?.id ?? ''
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState('')
  const [choices, setChoices] = useState<Choices>({})
  function add(list: FileList) {
    const next = [...files, ...Array.from(list)]
    const message = fileError(next)
    setError(message || '')
    if (!message) setFiles(next)
  }
  return (
    <fieldset disabled={busy} className="min-w-0 space-y-5 rounded-xl border bg-card p-5">
      <div className="grid items-start gap-5 lg:grid-cols-2">
        {isDemo ? (
          <div className="flex min-h-48 flex-col items-center justify-center rounded-lg border border-dashed border-blue-200 bg-blue-50/40 p-5 text-center">
            <Files size={32} className="mb-3 text-blue-600" />
            <h3 className="text-lg font-semibold">50 张内置样票</h3>
            <p className="mt-2 text-muted-foreground">
              42 张待确认，8 张待核对。模拟同类费用、重复票据和模糊发票。
            </p>
          </div>
        ) : (
          <div className="min-w-0">
            <label
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                if (!busy) add(e.dataTransfer.files)
              }}
              className="flex min-h-48 cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-blue-300 bg-blue-50/40 p-5 text-center hover:bg-blue-50 focus-within:ring-2 focus-within:ring-blue-500"
            >
              <UploadCloud size={32} className="mb-3 text-blue-600" />
              <strong className="text-base">{files.length ? '继续添加发票' : '点击选择或拖入发票'}</strong>
              <p className="mt-2 text-muted-foreground">JPG、PNG 或单页 PDF，每个文件一张发票</p>
              <p className="mt-2 font-medium text-blue-700">已选 {files.length} / 50</p>
              <input
                className="sr-only"
                type="file"
                aria-label="选择发票"
                multiple
                accept={accepted}
                onChange={(e) => {
                  if (e.target.files) add(e.target.files)
                  e.target.value = ''
                }}
              />
            </label>
            {error && (
              <p role="alert" className="mt-2 text-rose-700">
                {error}
              </p>
            )}
            <ul className="max-h-40 divide-y overflow-auto">
              {files.map((file, i) => (
                <li key={i} className="flex items-center justify-between gap-3 py-2">
                  <span className="truncate">{file.name}</span>
                  <button
                    aria-label={'移除 ' + file.name}
                    onClick={() => {
                      setFiles(files.filter((_, k) => i !== k))
                      setError('')
                    }}
                  >
                    <X size={16} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="space-y-4">
          <label>
            入账期间
            <select className={input} value={periodId} onChange={(e) => setChosen(e.target.value)}>
              <option value="">{isError ? '加载期间失败' : open.length ? '选择开放期间' : '无开放期间'}</option>
              {open.map((p) => (
                <option key={p.id} value={p.id}>
                  {formatPeriod(p.year, p.month)}
                </option>
              ))}
            </select>
          </label>
          {!isDemo && (
            <>
              <p className="text-sm text-muted-foreground">
                只有整批适用时才填写共同信息，其余票据可在核对时按组补充。
              </p>
              <ChoiceFields upload catalog={catalog} value={choices} onChange={setChoices} />
            </>
          )}
          <button
            className={primary}
            disabled={busy || !periodId || (!isDemo && !files.length)}
            onClick={() => create(periodId, choices, files)}
          >
            {busy ? '正在创建…' : isDemo ? '体验 50 张样票' : '开始智能处理'}
          </button>
        </div>
      </div>
    </fieldset>
  )
}

function Processing({
  batch,
  files,
  busy,
  upload,
  exclude,
  received,
  errors,
}: {
  batch: Batch
  files: Map<string, File>
  busy: boolean
  upload: (files: Map<string, File>) => void
  exclude: () => void
  received: string[]
  errors: Record<string, string>
}) {
  const missing = batch.items.filter((i) => !i.document_id && !received.includes(i.client_file_id))
  const pending = missing.filter((i) => files.has(i.client_file_id))
  const total = batch.items.length
  const count =
    batch.status === 'uploading'
      ? total - missing.length
      : batch.items.filter((i) => !['pending', 'uploaded', 'processing', 'generating'].includes(i.status)).length
  return (
    <section className="space-y-3 rounded-xl border bg-card p-5">
      <h3 aria-live="polite" className="font-medium">
        {batch.status === 'uploading' ? '已接收' : batch.status === 'generating' ? '已处理' : '识别进度'} {count} /{' '}
        {total}
      </h3>
      <progress className="h-2 w-full accent-blue-600" max={total} value={count} />
      {batch.status === 'uploading' ? (
        <>
          <p className="text-muted-foreground">请等文件全部接收后再离开。中途关闭页面可从历史批次补传。</p>
          {missing.map((i) => (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t py-2" key={i.id}>
              <span className="break-all">{i.file_name}</span>
              {busy ? (
                '等待接收'
              ) : (
                <>
                  <span className="text-rose-700">{errors[i.client_file_id]}</span>
                  <label className={button + ' cursor-pointer'}>
                    补传同名文件
                    <input
                      type="file"
                      className="sr-only"
                      accept={accepted}
                      onChange={(e) => {
                        const file = e.target.files?.[0]
                        if (file) upload(new Map([[i.client_file_id, file]]))
                        e.target.value = ''
                      }}
                    />
                  </label>
                </>
              )}
            </div>
          ))}
          {!busy && (
            <div className="flex flex-wrap gap-2">
              {!!pending.length && (
                <button className={button} onClick={() => upload(files)}>
                  重试未接收文件
                </button>
              )}
              {!!count && (
                <button
                  className={button}
                  onClick={() => {
                    if (!missing.length || window.confirm('确认排除上方 ' + missing.length + ' 个未收到的文件？'))
                      exclude()
                  }}
                >
                  {missing.length ? '排除未收到的文件并处理其余票据' : '完成上传并开始处理'}
                </button>
              )}
            </div>
          )}
        </>
      ) : (
        <p className="text-muted-foreground">任务在后台继续，可稍后从历史批次返回查看。</p>
      )}
    </section>
  )
}

function Workspace({ ocr, write }: { ocr: boolean; write: boolean }) {
  const { batch: id } = useSearch({ from: '/authenticated/original-documents/batches' })
  const navigate = useNavigate()
  const client = useQueryClient()
  const actor = useUserStore((s) => s.user?.id)
  const { periods } = useCurrentPeriod()
  function period(pid: string) {
    const p = periods.find((p) => p.id === pid)
    return p ? formatPeriod(p.year, p.month) : '入账期间'
  }
  const catalog = useCatalog()
  const [rules, setRules] = useState(false)
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [received, setReceived] = useState<string[]>([])
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [source, setSource] = useState<{ id: string; files: Map<string, File> }>()
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => {
    if (!busy) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy])
  const history = useQuery({
    ...readRetry,
    queryKey: ['invoice-history', actor, offset],
    queryFn: async () => (await api.get<Batch[]>(path, { params: { offset, limit: 10 } })).data,
    enabled: !id,
    staleTime: 0,
  })
  const detail = useQuery({
    ...readRetry,
    queryKey: ['invoice-batch', actor, id],
    queryFn: async ({ signal }) => (await api.get<Batch>(path + '/' + id, { signal })).data,
    enabled: !!id,
    refetchInterval: (q) =>
      ['processing', 'generating'].includes(q.state.data?.status ?? '') ? (q.state.error ? 10000 : 3000) : false,
    staleTime: 0,
  })
  const batch = detail.data
  const status = batch?.status
  useEffect(() => {
    if (status && status !== 'processing' && status !== 'generating') {
      for (const key of ['original-documents', 'original-document', 'vouchers'])
        void client.invalidateQueries({ queryKey: [key] })
    }
  }, [status, client])
  const live = status === 'generating' || status === 'processing'
  function update(data: Batch) {
    client.setQueryData(['invoice-batch', actor, data.id], data)
  }
  async function run(fn: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (e) {
      if (!(e instanceof Error && e.name === 'AbortError')) setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }
  async function upload(current: Batch, files: Map<string, File>) {
    setReceived([])
    setErrors({})
    const abort = new AbortController()
    controller.current = abort
    const result = await uploadFiles(current, files, abort.signal, (key) => setReceived((prev) => [...prev, key]))
    setErrors(result.errors)
    if (result.batch.status !== 'uploading') setSource(undefined)
    update(result.batch)
  }
  function create(period_id: string, context: Choices, files: File[]) {
    void run(async () => {
      const slots = manifest(files)
      const { data } = await api.post<Batch>(path, { period_id, context, files: slots })
      update(data)
      const fileMap = new Map(slots.map((s, i) => [s.client_file_id, files[i]]))
      setSource({ id: data.id, files: fileMap })
      setReceived([])
      setErrors({})
      await navigate({ to: batchRoute, search: { batch: data.id } })
      if (!isDemo) await upload(data, fileMap)
    })
  }
  function mutate(action: string, body = {}) {
    void run(async () => {
      update((await api.post<Batch>(path + '/' + id + '/' + action, body)).data)
    })
  }
  return (
    <main className="mx-auto max-w-7xl space-y-5 p-4 md:p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link
            to={id ? batchRoute : '/original-documents'}
            search={{}}
            onClick={() => {
              setError('')
              setReceived([])
              setErrors({})
            }}
            className={link + ' mb-2 inline-flex items-center gap-1 text-sm'}
          >
            <ArrowLeft size={15} />
            {id ? '我的批次' : '原始凭证'}
          </Link>
          <h2 className="text-2xl font-bold">发票批量制单</h2>
          <p className="mt-1 text-muted-foreground">
            {batch
              ? period(batch.period_id) + ' · ' + batch.items.length + ' 张 · ' + batchLabels[batch.status]
              : '自动识别票据、查重并匹配科目，核对异常后一次确认。'}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {id && (
            <button
              className={button}
              disabled={busy || detail.isFetching}
              onClick={() => {
                setError('')
                void detail.refetch()
              }}
            >
              <RefreshCw size={15} />
              刷新
            </button>
          )}
          {!isDemo && (
            <button className={button} disabled={busy} onClick={() => setRules(true)}>
              <Settings2 size={15} />
              企业规则
            </button>
          )}
          {!isDemo && batch && !['cancelled', 'completed'].includes(batch.status) && (
            <button
              className={button}
              disabled={busy}
              onClick={() => {
                if (window.confirm('确认取消批次并停止未执行项？已生成的草稿和已上传的原件仍会保留。'))
                  mutate('cancel')
              }}
            >
              取消批次
            </button>
          )}
        </div>
      </header>
      {isDemo ? (
        <p className={warning}>
          本地模拟 · 只使用内置样票，生成的草稿仅保存在当前演示账套。不会上传文件或调用外部模型。
        </p>
      ) : !ocr ? (
        <p className={warning}>
          优先在本地核对 PDF 文字和二维码。尚未配置阿里云
          OCR，无法在本地读取的票据可人工补录或待配置后重试。外部模型建议需单独启用。
        </p>
      ) : (
        !id && (
          <p className="rounded-lg bg-blue-50 px-4 py-3 text-blue-900">
            优先在本地核对 PDF 文字和二维码。无法在本地读取的票据将发送至已配置的阿里云
            OCR。单独启用外部模型建议后，部分项目字段会用于推荐科目。
          </p>
        )
      )}
      {!write && <p className={warning}>当前仅开放分析与预览，未启用批量生成草稿。</p>}
      {batch && (batch.context.template_id || batch.context.credit_code) && (
        <p className="text-sm text-muted-foreground">
          本批共同信息 {batch.context.credit_code && ' · 贷方 ' + batch.context.credit_code}{' '}
          {batch.context.template_id &&
            ' · 模板 ' + (catalog.templates.find((t) => t.id === batch.context.template_id)?.name ?? '请核实')}
        </p>
      )}
      {catalog.failed && <p className={warning}>科目或模板加载失败，请刷新后再选择。</p>}
      {(error || (!!detail.error && id) || (!!history.error && !id)) && (
        <p role="alert" className={warning}>
          {error || errorText(id ? detail.error : history.error)}
        </p>
      )}
      {!id ? (
        <>
          {(!isDemo || history.data?.length === 0) && <Start catalog={catalog} busy={busy} create={create} />}
          <section className="rounded-xl border bg-card p-5">
            <h3 className="mb-3 font-semibold">我的批次</h3>
            {history.isLoading
              ? '加载中…'
              : history.data?.length === 0 && <p className="text-muted-foreground">暂无历史批次</p>}
            {history.data?.map((b) => (
              <Link
                key={b.id}
                to={batchRoute}
                search={{ batch: b.id }}
                onClick={() => {
                  setError('')
                  setErrors({})
                  setReceived([])
                }}
                className="flex flex-wrap items-center justify-between gap-3 border-t py-4 hover:bg-slate-50"
              >
                <span className="font-medium">
                  {period(b.period_id)} {b.items.length} 张
                </span>
                <span>
                  {batchLabels[b.status]} · 已生成 {b.items.filter((i) => i.status === 'generated').length} 张
                </span>
                <span className="flex items-center gap-3 text-muted-foreground">
                  {new Date(b.created_at).toLocaleString()} <ChevronRight size={16} />
                </span>
              </Link>
            ))}
            {(offset > 0 || history.data?.length === 10) && (
              <div className="flex gap-2">
                <button className={button} disabled={!offset} onClick={() => setOffset(offset - 10)}>
                  上一页
                </button>
                <button
                  className={button}
                  disabled={history.data?.length !== 10}
                  onClick={() => setOffset(offset + 10)}
                >
                  下一页
                </button>
              </div>
            )}
          </section>
        </>
      ) : !batch ? (
        detail.isLoading && <p>正在加载批次…</p>
      ) : (
        <>
          {(live || status === 'uploading') && (
            <Processing
              batch={batch}
              busy={busy}
              received={received}
              errors={errors}
              files={source?.id === id ? source.files : new Map()}
              upload={(files) => void run(() => upload(batch, files))}
              exclude={() =>
                mutate('finalize', {
                  exclude_file_ids: batch.items.filter((i) => !i.document_id).map((i) => i.client_file_id),
                })
              }
            />
          )}
          {status !== 'uploading' && status !== 'processing' && (
            <Workbench
              key={batch.id}
              batch={batch}
              period={period(batch.period_id)}
              catalog={catalog}
              canWrite={write}
              refresh={detail.refetch}
              update={update}
            />
          )}
        </>
      )}
      {rules && <Rules catalog={catalog} items={batch?.items ?? []} close={() => setRules(false)} />}
    </main>
  )
}

export default function InvoiceBatches() {
  const can = useUserStore((s) => s.can('voucher:create'))
  const capability = useCapabilities()
  if (!can || !capability.data?.enabled)
    return (
      <div className="p-6">
        <p className={warning}>
          {!can
            ? '当前角色没有制单权限'
            : capability.isLoading
              ? '正在检查批量制单权限…'
              : capability.error
                ? errorText(capability.error)
                : '管理员尚未启用发票批量制单。'}
        </p>
        <Link to="/original-documents" className={link}>
          返回原始凭证
        </Link>
      </div>
    )
  return <Workspace ocr={capability.data.ocr_configured} write={capability.data.write_enabled} />
}
