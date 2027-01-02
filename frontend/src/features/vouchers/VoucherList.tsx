import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import api from '@/lib/api'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { periodDates } from '@/lib/periodDates'
import type { Period } from '@/types/period'
import { PeriodYearOptions } from '@/components/layout/PeriodYearOptions'
import { DataTable, type ColumnDef } from '@/components/DataTable/DataTable'
import { DataTablePagination } from '@/components/DataTable/DataTablePagination'
import { StatusBadge } from '@/components/StatusBadge'
import { Plus, X } from 'lucide-react'
import type { Voucher as VoucherItem, PaginatedVouchers as VoucherListResponse } from './useVouchers'
import { BatchReviewDialog, type Batch } from './BatchReviewDialog'
import { useUserStore } from '@/stores/userStore'
import { fen, yuan } from '@/lib/money'
import { reviewActionIssues } from './reviewReadiness'
import { VoucherStatusLabels } from '@/lib/constants'
import { isDemo } from '@/demo/mode'
import { VoucherExportButton } from './VoucherExportButton'

function formatDate(iso: string) {
  return iso?.slice(0, 10) || '日期缺失'
}

function getFirstSummary(entries: VoucherItem['entries']): string {
  if (!entries || entries.length === 0) return '-'
  const summary = entries[0].summary || '摘要缺失'
  return summary.length > 30 ? summary.slice(0, 30) + '...' : summary
}

function rangeIssue(period: Period | undefined, periods: Period[], from: string, to: string) {
  if (from && to && from > to) return '开始日期不能晚于结束日期'
  if (period) {
    const { min, max } = periodDates(period)
    if ([from, to].some(d => d && (d < min || d > max))) {
      return '日期超出工作期间，请选择全部期间或指定年度'
    }
  } else if (from && to) {
    const year = from.slice(0, 4)
    if (year === to.slice(0, 4) && !periods.some(p => p.year === Number(year))) {
      return year + ' 年无会计期间'
    }
  }
  return ''
}

export interface VoucherListFilters {
  userId: string
  workPeriodId: string
  allPeriods: boolean
  page: number
  pageSize: number
  keyword: string
  statusFilter: string
  dateFrom: string
  dateTo: string
  sort: string
  sortOrder: 'asc' | 'desc'
}

interface ListProps {
  saved?: VoucherListFilters
  remember?: (filters: VoucherListFilters) => void
}

export default function VoucherList({ saved, remember }: ListProps) {
  const userId = useUserStore(s => s.user?.id)
  const { currentPeriod, periods, isLoading, isError } = useCurrentPeriod()
  if (!currentPeriod) {
    return <p className="p-6">{isLoading ? '加载中…' : isError ? '期间加载失败，请刷新后重试' : '暂无会计期间'}</p>
  }
  const restore = saved && saved.userId === userId && saved.workPeriodId === currentPeriod.id
  return <VoucherResults key={userId + ':' + currentPeriod.id} period={currentPeriod} periods={periods}
    saved={restore ? saved : undefined} remember={remember} />
}

function VoucherResults({ period, periods, saved, remember }: ListProps & { period: Period; periods: Period[] }) {
  const [allPeriods, setAllPeriods] = useState(saved?.allPeriods ?? false)
  const periodId = allPeriods ? '' : period.id
  const navigate = useNavigate()
  const { can, user } = useUserStore()
  const [page, setPage] = useState(saved?.page ?? 1)
  const [pageSize, setPageSize] = useState(saved?.pageSize ?? 20)
  const [keyword, setKeyword] = useState(saved?.keyword ?? '')
  const search = useSearch({ strict: false }) as { status?: string }
  const [statusFilter, setStatusFilter] = useState(() => saved?.statusFilter ??
    (search.status && Object.hasOwn(VoucherStatusLabels, search.status) ? search.status : ''))
  const [dateFrom, setDateFrom] = useState(saved?.dateFrom ?? '')
  const [dateTo, setDateTo] = useState(saved?.dateTo ?? '')
  // A year is a date shortcut, never a change to the global working month.
  const year = dateFrom.slice(0, 4)
  const annual = allPeriods && dateFrom === year + '-01-01' && dateTo === year + '-12-31'
  const yearMonths = annual ? periods.filter(p => p.year === Number(year)).length : 0
  const customDates = allPeriods && !yearMonths && !!(dateFrom || dateTo)
  const scope = periodId || (yearMonths ? year : customDates ? 'custom' : '')
  const rangeError = rangeIssue(allPeriods ? undefined : period, periods, dateFrom, dateTo)
  const [sort, setSort] = useState(saved?.sort ?? 'date')
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>(saved?.sortOrder ?? 'desc')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [batch, setBatch] = useState<Batch | null>(null)
  const clearSelection = () => {
    setSelectedIds([])
    setBatch(null)
  }

  function rememberFilters() {
    if (user) remember?.({
      userId: user.id, workPeriodId: period.id, allPeriods, page, pageSize,
      keyword, statusFilter, dateFrom, dateTo, sort, sortOrder,
    })
  }

  // Only the list paginates. The workbook uses this same scope and sorting.
  const filters: Record<string, string> = { sort, order: sortOrder }
  if (periodId) filters.period_id = periodId
  if (keyword) filters.keyword = keyword
  if (statusFilter) filters.status = statusFilter
  if (dateFrom) filters.date_from = dateFrom
  if (dateTo) filters.date_to = dateTo

  const { data: results, isLoading, isError, isFetching, refetch } = useQuery({
    enabled: !rangeError,
    staleTime: 0,
    queryKey: ['vouchers', periodId, page, pageSize, keyword, statusFilter, dateFrom, dateTo, sort, sortOrder],
    queryFn: async () => {
      const params = { ...filters, page, page_size: pageSize }
      const { data } = await api.get<VoucherListResponse>('/vouchers', { params })
      return data
    },
  })

  const data = rangeError ? undefined : results

  function changeScope(value: string) {
    const selectedYear = value && value !== period.id ? value : ''
    setAllPeriods(value !== period.id)
    setDateFrom(selectedYear ? selectedYear + '-01-01' : '')
    setDateTo(selectedYear ? selectedYear + '-12-31' : '')
    setPage(1)
    clearSelection()
  }

  function clearFilters() {
    changeScope(period.id)
    setKeyword('')
    setStatusFilter('')
  }

  const hasFilters = allPeriods || keyword || statusFilter || dateFrom || dateTo
  function actionFor(row: VoucherItem) {
    if (row.status === 'submitted' && user?.id && can('voucher:audit') && row.creator_id !== user?.id) return 'audit'
    if (row.status === 'audited' && can('voucher:post')) return 'post'
    return null
  }

  // A selection is valid only for rows still present on this page.
  const selected = (data?.items ?? []).filter(item => selectedIds.includes(item.id) && actionFor(item))
  const issues = selected.flatMap(item =>
    reviewActionIssues(item).map(issue => `${item.voucher_no} ${issue}`),
  )
  const action = selected.length && selected.every(item => actionFor(item) === actionFor(selected[0]))
    ? actionFor(selected[0]) : null
  const ready = !isError && !isFetching && !issues.length && selected.length === selectedIds.length && !!action

  const columns: ColumnDef<VoucherItem>[] = [
    {
      key: 'voucher_no',
      header: '凭证号',
      accessorKey: 'voucher_no',
      width: '191px',
      sortable: true,
      cell: (item) => (
        <Link
          to="/vouchers/$voucherId"
          params={{ voucherId: item.id }}
          state={{ fromVoucherList: true }}
          onClick={event => {
            event.stopPropagation()
            rememberFilters()
          }}
          className="block break-all font-mono text-sm text-accent hover:underline"
        >
          {item.voucher_no}
        </Link>
      ),
    },
    {
      key: 'date',
      header: '日期',
      width: '120px',
      sortable: true,
      cell: (item) => <span className="text-sm">{formatDate(item.date)}</span>,
    },
    {
      key: 'summary',
      header: '摘要',
      width: '34%',
      cell: (item) => (
        <span className="block truncate text-sm text-muted-foreground">
          {getFirstSummary(item.entries)}
        </span>
      ),
    },
    {
      key: 'debit',
      header: '借方合计',
      width: '140px',
      className: 'text-right',
      cell: (item) => {
        const debit = (item.entries ?? []).reduce((sum, e) => sum + fen(e.debit_amount), 0n)
        return (
          <span className="text-sm font-mono">
            {debit !== 0n ? yuan(debit) : ''}
          </span>
        )
      },
    },
    {
      key: 'credit',
      header: '贷方合计',
      width: '140px',
      className: 'text-right',
      cell: (item) => {
        const credit = (item.entries ?? []).reduce((sum, e) => sum + fen(e.credit_amount), 0n)
        return (
          <span className="text-sm font-mono">
            {credit !== 0n ? yuan(credit) : ''}
          </span>
        )
      },
    },
    {
      key: 'status',
      header: '状态',
      width: '100px',
      cell: (item) => <StatusBadge status={item.status} label={VoucherStatusLabels[item.status] ?? item.status} />,
    },
    {
      key: 'attachments',
      header: '附件',
      width: '72px',
      cell: (item) => (
        <span className="text-sm text-muted-foreground">
          {item.attachments > 0 ? item.attachments : '-'}
        </span>
      ),
    },
  ]

  return (
    <div className="p-6">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h2 className="text-2xl font-bold">凭证列表</h2>
          <p className="text-sm text-muted-foreground mt-1">管理和查询所有会计凭证</p>
        </div>
        <Link
          to="/vouchers/new"
          className="flex items-center gap-1.5 rounded-md bg-accent px-4 py-2 text-sm text-white font-medium hover:bg-accent/90"
        >
          <Plus size={16} />
          录入凭证
        </Link>
      </div>

      {(isError || issues.length > 0) && (
        <div role="alert" className="mb-4 flex items-center justify-between gap-3 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <span>{isError ? '凭证加载失败' : issues.join('；')}</span>
          <button className="shrink-0 text-accent" disabled={isFetching} onClick={() => refetch()}>
            重新加载
          </button>
        </div>
      )}

      {selectedIds.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-md border bg-accent/5 px-4 py-3 text-sm">
          <span>本页已选 {selected.length} 张凭证</span>
          {selected.length !== selectedIds.length ? (
            <span role="alert">列表已变化，请重新选择</span>
          ) : !action && <span>审核与记账请分别选择</span>}
          <button onClick={clearSelection} className="ml-auto text-xs text-accent">取消选择</button>
          {action && (
            <button
              onClick={() => { if (ready) setBatch({ rows: selected, action }) }}
              disabled={!ready}
              className="rounded-md bg-accent px-3 py-1.5 text-white disabled:opacity-50"
            >
              {action === 'audit' ? '批量审核' : '批量记账'}
            </button>
          )}
        </div>
      )}
      {batch && (
        <BatchReviewDialog
          batch={batch}
          valid={ready && action === batch.action && selected.length === batch.rows.length &&
            batch.rows.every((row, i) => row === selected[i])}
          onClose={processed => { setBatch(null); if (processed) setSelectedIds([]) }}
        />
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-end gap-3 mb-4">
        <label className="text-xs font-medium text-muted-foreground">
          查询范围
          <select
            value={scope}
            onChange={e => changeScope(e.target.value)}
            className="mt-1 block rounded-md border px-2.5 py-1.5 bg-background text-foreground"
          >
            <option value={period.id}>工作期间 · {period.year}年{period.month}月</option>
            <PeriodYearOptions periods={periods} shortcutYear={period.year} />
            {customDates && <option value="custom" disabled>自定义日期</option>}
            <option value="">全部期间</option>
          </select>
        </label>
        <div>
          <label className="block text-xs font-medium mb-1 text-muted-foreground">关键词</label>
          <input
            type="text"
            value={keyword}
            onChange={(e) => { clearSelection(); setKeyword(e.target.value); setPage(1) }}
            placeholder="凭证号/摘要..."
            className="w-44 rounded-md border px-2.5 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-accent"
          />
        </div>
        <div>
          <label className="block text-xs font-medium mb-1 text-muted-foreground">状态</label>
          <select
            aria-label="状态"
            value={statusFilter}
            onChange={(e) => { clearSelection(); setStatusFilter(e.target.value); setPage(1) }}
            className="rounded-md border px-2.5 py-1.5 text-xs bg-background focus:outline-none focus:ring-1 focus:ring-accent"
          >
            <option value="">全部</option>
            <option value="draft">草稿</option>
            <option value="submitted">待审核</option>
            <option value="rejected">已退回</option>
            <option value="audited">已审核</option>
            <option value="posted">已记账</option>
            <option value="reversed">已冲销</option>
          </select>
        </div>
        <div>
          <label htmlFor="voucher-date-from" className="block text-xs font-medium mb-1 text-muted-foreground">开始日期</label>
          <input
            id="voucher-date-from"
            type="date"
            value={dateFrom}
            onChange={(e) => { clearSelection(); setDateFrom(e.target.value); setPage(1) }}
            className="rounded-md border px-2.5 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-accent"
          />
        </div>
        <div>
          <label htmlFor="voucher-date-to" className="block text-xs font-medium mb-1 text-muted-foreground">结束日期</label>
          <input
            id="voucher-date-to"
            type="date"
            value={dateTo}
            onChange={(e) => { clearSelection(); setDateTo(e.target.value); setPage(1) }}
            className="rounded-md border px-2.5 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-accent"
          />
        </div>
        {hasFilters && (
          <button
            onClick={clearFilters}
            className="flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-gray-50"
          >
            <X size={14} />
            清除筛选
          </button>
        )}
        <span className="text-xs text-muted-foreground ml-auto">
          {data ? `共 ${data.total} 条` : ''}
        </span>
        {!isDemo && can('report:export') && (
          <VoucherExportButton filters={filters} disabled={isFetching || isError || !data?.total} />
        )}
      </div>

      {/* Table */}
      {rangeError ? (
        <p role="alert" className="mb-3 text-sm text-amber-800">{rangeError}</p>
      ) : allPeriods && (
        <p role="status" className="mb-3 text-sm text-muted-foreground">
          {yearMonths > 0 && yearMonths < 12 && `${year} 年仅有 ${yearMonths} 个会计期间。`}
          录入凭证仍使用工作期间 {period.year}年{period.month}月。
        </p>
      )}
      <DataTable
        columns={columns}
        data={data?.items || []}
        total={data?.total || 0}
        page={page}
        pageSize={pageSize}
        onPaginationChange={(p, ps) => { clearSelection(); setPage(p); setPageSize(ps) }}
        isLoading={isLoading}
        sort={sort}
        sortOrder={sortOrder}
        onSortChange={(s, o) => { clearSelection(); setSort(s); setSortOrder(o) }}
        selectable={can('voucher:audit') || can('voucher:post')}
        canSelectRow={row => !!actionFor(row)}
        selectedRows={selectedIds}
        onSelectionChange={setSelectedIds}
        getId={(row) => row.id}
        onRowClick={row => {
          rememberFilters()
          navigate({ to: '/vouchers/$voucherId', params: { voucherId: row.id }, state: { fromVoucherList: true } })
        }}
        footer={
          <DataTablePagination
            page={page}
            total={data?.total || 0}
            pageSize={pageSize}
            onPageChange={p => { clearSelection(); setPage(p) }}
            onPageSizeChange={size => { clearSelection(); setPage(1); setPageSize(size) }}
          />
        }
      />
    </div>
  )
}
