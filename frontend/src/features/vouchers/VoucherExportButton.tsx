import { useState } from 'react'
import { Download } from 'lucide-react'
import api from '@/lib/api'

interface Props {
  filters: Record<string, string>
  disabled: boolean
}

export function VoucherExportButton({ filters, disabled }: Props) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function download() {
    setPending(true)
    setError('')
    try {
      const { data, headers } = await api.get<Blob>('/vouchers/export', {
        params: filters, responseType: 'blob', timeout: 120_000,
      })
      if (!data.size || !data.type.includes('spreadsheetml.sheet')) throw new Error('Invalid workbook')
      const link = document.createElement('a')
      const filename = /filename="(vouchers-\d{8}-\d{6}\.xlsx)"/.exec(headers['content-disposition'])
      link.download = filename?.[1] ?? 'vouchers.xlsx'
      link.href = URL.createObjectURL(data)
      document.body.appendChild(link)
      try {
        link.click()
      } finally {
        link.remove()
        window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
      }
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status
      setError(status === 403 ? '没有凭证导出权限' : '导出失败，请重试或缩小查询范围')
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <button type="button" disabled={disabled || pending} onClick={download}
        className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-accent disabled:opacity-50">
        <Download size={14} />{pending ? '正在导出…' : '导出 Excel'}
      </button>
      <span className="text-muted-foreground">导出所有页的筛选结果，含全部分录</span>
      {error && <span role="alert" className="text-red-700">{error}</span>}
    </div>
  )
}
