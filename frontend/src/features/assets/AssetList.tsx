import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api from '@/lib/api'
import { periodDates } from '@/lib/periodDates'
import { Plus, Pencil, TrendingDown, Ban } from 'lucide-react'

import type { FixedAsset } from '@/types/asset'
import { useAssetPeriod } from './useAssetPeriod'

const DEPRECIATION_LABELS = {
  available: '计提折旧', recorded: '已计提', legacy_review: '核对并计提',
  later_recorded: '后期已计提', before_purchase: '尚未购置', inactive: '非在用',
  fully_depreciated: '已提足', closed: '已结账',
  earlier_missing: '前期缺提', expired_review: '期限已满，请核对', catch_up_review: '核对并补提',
}

interface ChargeRequest {
  period_id: string
  confirm_catch_up?: boolean
  confirmed_legacy_accumulated?: string
  confirmed_legacy_months?: number
}

interface Disposal {
  asset: FixedAsset
  periodId: string
  date: string
  amount: string
}

function assetError(e: unknown, fallback: string) {
  const data = (e as { response?: { data?: { error?: { message?: string }; detail?: string } } })?.response?.data
  return data?.error?.message || (typeof data?.detail === 'string' ? data.detail : fallback)
}

interface PaginatedAssets {
  items: FixedAsset[]
  total: number
  page: number
  page_size: number
  pages: number
}

const STATUS_LABELS: Record<string, { label: string; color: string }> = {
  in_use: { label: '使用中', color: 'bg-green-100 text-green-700' },
  disposed: { label: '已处置', color: 'bg-gray-100 text-gray-500' },
  cleared: { label: '已清理', color: 'bg-red-100 text-red-700' },
}

function fmt(n: string): string {
  return Number(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export default function AssetList() {
  const queryClient = useQueryClient()
  const { periods, period, selectPeriod, isError: periodError } = useAssetPeriod()
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState('')
  const [category, setCategory] = useState('')
  const [showForm, setShowForm] = useState(false)
  const [disposal, setDisposal] = useState<Disposal | null>(null)
  const [editing, setEditing] = useState<FixedAsset | null>(null)

  // Form fields
  const [formCode, setFormCode] = useState('')
  const [formName, setFormName] = useState('')
  const [formCategory, setFormCategory] = useState('')
  const [formDate, setFormDate] = useState('')
  const [formAmount, setFormAmount] = useState('')
  const [formSalvage, setFormSalvage] = useState('0')
  const [formMonths, setFormMonths] = useState('60')
  const [formMethod, setFormMethod] = useState('straight')
  const [formDept, setFormDept] = useState('')
  const [formError, setFormError] = useState('')

  const { data, isLoading, isError } = useQuery<PaginatedAssets>({
    queryKey: ['fixed-assets', page, status, category, period?.id],
    queryFn: async () => {
      const params: Record<string, string | number> = { page, page_size: 20 }
      if (period) params.period_id = period.id
      if (status) params.status = status
      if (category) params.category = category
      const { data } = await api.get<PaginatedAssets>('/fixed-assets', { params })
      return data
    },
  })

  const refreshAssets = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: ['fixed-assets'] }),
    queryClient.invalidateQueries({ queryKey: ['asset-reports'] }),
    queryClient.invalidateQueries({ queryKey: ['period-check'] }),
  ])

  const createMut = useMutation({
    mutationFn: (body: unknown) => api.post('/fixed-assets', body),
    onSuccess: () => { resetForm(); return refreshAssets() },
    onError: (e: unknown) => setFormError(assetError(e, '创建失败')),
  })

  const updateMut = useMutation({
    mutationFn: ({ id, body }: { id: string; body: unknown }) => api.put(`/fixed-assets/${id}`, body),
    onSuccess: () => { resetForm(); return refreshAssets() },
    onError: (e: unknown) => setFormError(assetError(e, '更新失败')),
  })

  const depreciateMut = useMutation({
    mutationFn: ({ id, body }: { id: string; body: ChargeRequest }) =>
      api.post('/fixed-assets/' + id + '/depreciate', body),
    onSettled: () => Promise.all([
      refreshAssets(),
      queryClient.invalidateQueries({ queryKey: ['periods'] }),
    ]),
  })
  const chargeError = (depreciateMut.error as {
    response?: { data?: { error?: { message?: string } } }
  } | null)?.response?.data?.error?.message

  function requestCharge(asset: FixedAsset) {
    if (period?.status !== 'open' || depreciateMut.isPending) return
    const body: ChargeRequest = { period_id: period.id }
    const label = period.year + '年' + period.month + '月'
    if (asset.depreciation_status === 'catch_up_review') {
      if (!window.confirm(
        '“' + asset.name + '”在后续月份已有折旧记录。请核对 ' + label
        + '确实漏提。补提将更新后续开放月份的累计折旧和净值，保留已记录的各期折旧额。是否继续？'
      )) return
      body.confirm_catch_up = true
    } else if (asset.depreciation_status === 'legacy_review') {
      const reviewed = window.confirm(
        '旧卡片“' + asset.name + '”缺少分期记录，原累计折旧为 ' + fmt(asset.accumulated_depreciation)
        + ' 元。请对照历史账簿，确认该金额准确，' + label + '及以后尚未计提。确认后将计提本期折旧，不能倒序补计。'
      )
      if (!reviewed) return
      body.confirmed_legacy_accumulated = asset.accumulated_depreciation
      const input = window.prompt('请输入核实后的历史计提月数')
      if (input === null) return
      const months = Number(input)
      if (!Number.isInteger(months) || months < 1 || months >= asset.useful_life_months) {
        window.alert('历史计提月数应为正整数，且小于使用月数')
        return
      }
      body.confirmed_legacy_months = months
    } else if (asset.depreciation_status !== 'available'
      || !window.confirm('为“' + asset.name + '”计提 ' + label + '折旧？')) return
    depreciateMut.mutate({ id: asset.id, body })
  }

  const disposeMut = useMutation({
    mutationFn: ({ asset, periodId, date, amount }: Disposal) =>
      api.post('/fixed-assets/' + asset.id + '/dispose', {
        period_id: periodId, disposal_date: date, disposal_amount: amount,
      }),
    onSuccess: () => { setDisposal(null); return refreshAssets() },
  })

  function beginDisposal(asset: FixedAsset) {
    if (period?.status !== 'open') return
    const { defaultDate } = periodDates(period)
    disposeMut.reset()
    setDisposal({
      asset, periodId: period.id,
      date: asset.purchase_date > defaultDate ? asset.purchase_date : defaultDate, amount: '',
    })
  }

  const bounds = period && periodDates(period)

  function resetForm() { setShowForm(false); setEditing(null); setFormCode(''); setFormName(''); setFormCategory(''); setFormDate(''); setFormAmount(''); setFormSalvage('0'); setFormMonths('60'); setFormMethod('straight'); setFormDept(''); setFormError('') }

  function openCreate() { resetForm(); setShowForm(true) }
  function openEdit(a: FixedAsset) {
    setEditing(a); setFormCode(a.code); setFormName(a.name); setFormCategory(a.category)
    setFormDate(a.purchase_date); setFormAmount(a.purchase_amount.toString())
    setFormSalvage(a.salvage_value.toString()); setFormMonths(a.useful_life_months.toString())
    setFormMethod(a.depreciation_method); setFormDept(a.dept_id || ''); setShowForm(true)
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setFormError('')
    const body = {
      code: formCode.trim(), name: formName.trim(), category: formCategory.trim(),
      purchase_date: formDate, purchase_amount: formAmount,
      salvage_value: formSalvage, useful_life_months: parseInt(formMonths),
      depreciation_method: formMethod, dept_id: formDept || null,
    }
    if (editing) updateMut.mutate({ id: editing.id, body })
    else createMut.mutate(body)
  }

  return (
    <div className="p-6 max-w-7xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h2 className="text-2xl font-bold">固定资产</h2>
          <p className="text-sm text-muted-foreground mt-1">管理固定资产卡片、折旧和清理</p>
        </div>
        <button onClick={openCreate} className="flex items-center gap-1.5 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90">
          <Plus size={16} />新增资产
        </button>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 mb-4">
        <label className="flex items-center gap-2 text-sm">
          折旧期间
          <select value={period?.id ?? ''} disabled={depreciateMut.isPending || !!disposal}
            onChange={e => { selectPeriod(e.target.value); depreciateMut.reset() }}
            className="rounded-md border px-3 py-1.5">
            {periods.length === 0 && <option value="">暂无期间</option>}
            {periods.map(p => (
              <option key={p.id} value={p.id}>
                {p.year}年{p.month}月{p.status === 'closed' ? '（已结账）' : ''}
              </option>
            ))}
          </select>
        </label>
        <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }} className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent">
          <option value="">全部状态</option>
          <option value="in_use">使用中</option>
          <option value="disposed">已处置</option>
          <option value="cleared">已清理</option>
        </select>
        <input type="text" value={category} onChange={(e) => { setCategory(e.target.value); setPage(1) }} className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent" placeholder="筛选类别..." />
      </div>

      {periodError && <p role="alert" className="mb-4 text-sm text-red-600">加载会计期间失败，暂时不能计提折旧。</p>}
      {depreciateMut.isError && (
        <p role="alert" className="mb-4 text-sm text-red-600">{chargeError || '计提折旧失败，请刷新后重试。'}</p>
      )}
      {disposal && period && bounds && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <form role="dialog" aria-modal="true" aria-label="资产处置"
            className="w-full max-w-md space-y-4 rounded-lg bg-white p-6 shadow-xl"
            onSubmit={e => {
              e.preventDefault()
              if (period.status === 'open' && disposal.periodId === period.id && !disposeMut.isPending) {
                disposeMut.mutate(disposal)
              }
            }}>
            <h3 className="text-lg font-bold">处置资产 · {disposal.asset.name}</h3>
            <p className="text-sm text-muted-foreground">
              {period.year}年{period.month}月 · 当前净值 {fmt(disposal.asset.net_value)} 元。处置仅登记资产卡片，需另行制单。
            </p>
            <label className="block text-sm">处置日期
              <input type="date" required value={disposal.date}
                min={disposal.asset.purchase_date > bounds.min ? disposal.asset.purchase_date : bounds.min}
                max={bounds.max} onChange={e => setDisposal({ ...disposal, date: e.target.value })}
                className="mt-1 block w-full rounded-md border px-3 py-2" />
            </label>
            <label className="block text-sm">处置价款（元）
              <input type="number" required min="0" step="0.01" value={disposal.amount}
                onChange={e => setDisposal({ ...disposal, amount: e.target.value })}
                className="mt-1 block w-full rounded-md border px-3 py-2" />
            </label>
            {disposeMut.isError && (
              <p role="alert" className="text-sm text-red-600">{assetError(disposeMut.error, '处置失败，请核实日期和价款。')}</p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" disabled={disposeMut.isPending} onClick={() => setDisposal(null)}
                className="rounded-md border px-4 py-2 text-sm">取消</button>
              <button type="submit" disabled={disposeMut.isPending || period.status !== 'open' || disposal.periodId !== period.id}
                className="rounded-md bg-red-700 px-4 py-2 text-sm text-white disabled:opacity-50">确认处置</button>
            </div>
          </form>
        </div>
      )}
      {/* Form Modal */}
      {showForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="bg-white rounded-lg shadow-xl p-6 w-full max-w-lg max-h-[90vh] overflow-y-auto">
            <h3 className="text-lg font-bold mb-4">{editing ? '编辑资产' : '新增资产'}</h3>
            <form onSubmit={handleSubmit} className="space-y-3">
              {formError && <div className="rounded-md bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-600">{formError}</div>}
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-medium mb-1">资产编码</label>
                  <input type="text" value={formCode} onChange={(e) => setFormCode(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" maxLength={20} required />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">资产名称</label>
                  <input type="text" value={formName} onChange={(e) => setFormName(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" maxLength={100} required />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-medium mb-1">类别</label>
                  <input type="text" value={formCategory} onChange={(e) => setFormCategory(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" required />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">购置日期</label>
                  <input type="date" disabled={!!editing} value={formDate} onChange={(e) => setFormDate(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" required />
                </div>
              </div>
              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block text-sm font-medium mb-1">原值</label>
                  <input type="number" step="0.01" value={formAmount} onChange={(e) => setFormAmount(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-accent" required />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">残值</label>
                  <input type="number" step="0.01" value={formSalvage} onChange={(e) => setFormSalvage(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-accent" />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">使用月数</label>
                  <input type="number" value={formMonths} onChange={(e) => setFormMonths(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" required />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-medium mb-1">折旧方法</label>
                  <select value={formMethod} onChange={(e) => setFormMethod(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent">
                    <option value="straight">直线法</option>
                    <option value="double_declining">双倍余额递减法</option>
                    <option value="sum_of_years">年数总和法</option>
                  </select>
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">使用部门ID</label>
                  <input type="text" value={formDept} onChange={(e) => setFormDept(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-accent" placeholder="可选" />
                </div>
              </div>
              <div className="flex justify-end gap-3 pt-2">
                <button type="button" onClick={resetForm} className="rounded-md border px-4 py-2 text-sm hover:bg-gray-50">取消</button>
                <button type="submit" className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90">保存</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {isLoading && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">加载中...</div>}
      {isError && <div className="rounded-lg border bg-red-50 p-8 text-center"><p className="text-red-600 font-medium">加载失败</p></div>}

      {data && (
        <div className="rounded-lg border bg-card overflow-hidden">
          <table className="w-full">
            <thead>
              <tr className="border-b bg-gray-50">
                <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">编码</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">名称</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">类别</th>
                <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">原值</th>
                <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">累计折旧</th>
                <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">净值</th>
                <th className="px-3 py-2.5 text-center text-xs font-medium text-muted-foreground">状态</th>
                <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">操作</th>
              </tr>
            </thead>
            <tbody>
              {data.items.length === 0 && (
                <tr><td colSpan={8} className="px-4 py-12 text-center text-muted-foreground">暂无固定资产</td></tr>
              )}
              {data.items.map((a) => (
                <tr key={a.id} className="border-b hover:bg-gray-50/50">
                  <td className="px-3 py-2 text-sm font-mono text-xs text-muted-foreground">{a.code}</td>
                  <td className="px-3 py-2 text-sm font-medium">{a.name}</td>
                  <td className="px-3 py-2 text-sm text-muted-foreground">{a.category}</td>
                  <td className="px-3 py-2 text-right text-sm font-mono">{fmt(a.purchase_amount)}</td>
                  <td className="px-3 py-2 text-right text-sm font-mono">{fmt(a.accumulated_depreciation)}</td>
                  <td className="px-3 py-2 text-right text-sm font-mono font-medium">{fmt(a.net_value)}</td>
                  <td className="px-3 py-2 text-center">
                    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_LABELS[a.status]?.color || 'bg-gray-100'}`}>
                      {STATUS_LABELS[a.status]?.label || a.status}
                    </span>
                    {a.disposal_date && (
                      <div className="text-xs text-muted-foreground">{a.disposal_date} · {fmt(a.disposal_amount ?? '0')} 元</div>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <div className="flex items-center justify-end gap-1">
                      {a.status === 'in_use' && (
                        <>
                          <button
                            onClick={() => requestCharge(a)}
                            disabled={periodError || period?.status !== 'open' || depreciateMut.isPending
                              || !['available', 'legacy_review', 'catch_up_review'].includes(a.depreciation_status ?? '')}
                            className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-blue-600 hover:bg-blue-50 disabled:text-muted-foreground disabled:hover:bg-transparent"
                          >
                            <TrendingDown size={14} />
                            {a.missing_depreciation_month
                              ? '请先补提' + a.missing_depreciation_month
                              : a.depreciation_status ? DEPRECIATION_LABELS[a.depreciation_status] : '计提折旧'}
                          </button>
                          <button onClick={() => beginDisposal(a)} aria-label={'处置' + a.name}
                            disabled={periodError || period?.status !== 'open' || disposeMut.isPending
                              || ['before_purchase', 'inactive', 'later_recorded', 'earlier_missing', 'catch_up_review'].includes(a.depreciation_status ?? '')}
                            className="rounded p-1.5 hover:bg-red-50 disabled:opacity-40" title="处置">
                            <Ban size={14} className="text-red-500" />
                          </button>
                        </>
                      )}
                      <button onClick={() => openEdit(a)} disabled={a.status !== 'in_use'}
                        className="p-1.5 rounded hover:bg-gray-100 disabled:opacity-40" title="编辑">
                        <Pencil size={14} className="text-muted-foreground" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {data.pages > 1 && (
            <div className="flex items-center justify-between px-4 py-3 border-t bg-gray-50/50">
              <span className="text-sm text-muted-foreground">共 {data.total} 项</span>
              <div className="flex items-center gap-1">
                <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page === 1} className="px-3 py-1 text-sm rounded border hover:bg-gray-100 disabled:opacity-50">上一页</button>
                <span className="px-3 py-1 text-sm text-muted-foreground">{data.page} / {data.pages}</span>
                <button onClick={() => setPage((p) => Math.min(data.pages, p + 1))} disabled={page === data.pages} className="px-3 py-1 text-sm rounded border hover:bg-gray-100 disabled:opacity-50">下一页</button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
