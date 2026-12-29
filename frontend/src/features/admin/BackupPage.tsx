import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { AxiosError } from 'axios'
import { Archive, Download, RefreshCw } from 'lucide-react'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'
import type { ApiError } from '@/types/api'

interface Backup {
  id: string
  name: string
  created_at: string
  size_bytes: number
}

function message(error: Error, fallback: string) {
  return (error as AxiosError<ApiError>).response?.data?.error?.message || fallback
}

export default function BackupPage() {
  const canBackUp = useUserStore(s => s.can('admin:backup'))
  const actor = useUserStore(s => s.user?.id)
  const client = useQueryClient()
  const key = ['web-backups', actor]
  const [confirm, setConfirm] = useState(false)
  const list = useQuery({
    queryKey: key, enabled: canBackUp, retry: false,
    queryFn: async () => (await api.get<Backup[]>('/admin/backups')).data,
  })
  const create = useMutation({
    mutationFn: async () => (await api.post<Backup>('/admin/backup', null, { timeout: 910000 })).data,
    retry: false,
    onSuccess: (item) => {
      client.setQueryData<Backup[]>(key, rows => [item, ...(rows || []).filter(r => r.id !== item.id)])
      void client.invalidateQueries({ queryKey: key })
    },
  })
  const download = useMutation({
    mutationFn: async (item: Backup) => {
      const { data } = await api.get<Blob>('/admin/backups/' + item.id + '/download', {
        responseType: 'blob', timeout: 0,
      })
      if (!data.size || data.size !== item.size_bytes || data.type !== 'application/zip') {
        throw new Error('下载文件不完整')
      }
      const url = URL.createObjectURL(data)
      const link = document.createElement('a')
      link.href = url
      link.download = item.name
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 60000)
    },
  })
  if (!canBackUp) return <p role="alert" className="p-6">当前账号没有数据备份权限。</p>
  return (
    <main className="mx-auto max-w-5xl space-y-5 p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">数据备份</h1>
        <button className="inline-flex items-center gap-2 rounded-md bg-accent px-4 py-2 text-sm text-white disabled:opacity-50"
          disabled={create.isPending} onClick={() => setConfirm(true)}>
          <Archive size={16} />{create.isPending ? '正在生成并校验…' : '创建备份'}
        </button>
      </header>
      <div className="space-y-2 rounded-lg border bg-muted/30 p-4 text-sm leading-relaxed">
        <p>备份包含当前账套数据库、已登记的原始票据文件和校验清单。服务器配置和密钥需由运维人员另行保管。</p>
        <p>请在业务空闲时执行，期间不要删除票据。下载后请加密保存到其他设备，并按恢复手册在空库演练。</p>
      </div>
      {create.isError && <p role="alert" className="text-sm text-red-700">{message(create.error, '无法确认备份结果，请刷新列表核对后再试。')}</p>}
      {create.isSuccess && <p role="status" className="text-sm text-green-700">备份已生成并校验，请下载保存。</p>}
      {download.isError && <p role="alert" className="text-sm text-red-700">下载失败或文件不完整，请刷新列表后重试。</p>}
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">服务器备份记录</h2>
        <button className="inline-flex items-center gap-1 text-sm text-accent" disabled={list.isFetching}
          onClick={() => void list.refetch()}><RefreshCw size={14} />刷新列表</button>
      </div>
      {list.isLoading && <p>正在读取备份记录…</p>}
      {list.isError && <p role="alert">{message(list.error, '读取失败，请检查服务状态和权限。')}</p>}
      {list.isSuccess && !list.data.length && <p className="rounded-lg border p-6 text-center text-muted-foreground">暂无网页备份</p>}
      {list.isSuccess && !!list.data.length && (
        <div className="divide-y rounded-lg border">
          {list.data.map(row => (
            <div className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm" key={row.id}>
              <div className="space-y-1">
                <p>{new Date(row.created_at).toLocaleString('zh-CN', { hour12: false })} · {row.size_bytes.toLocaleString('zh-CN')} 字节</p>
                <p className="break-all font-mono text-xs text-muted-foreground">{row.name}</p>
              </div>
              <button className="inline-flex items-center gap-1 text-accent disabled:opacity-50" disabled={download.isPending}
                onClick={() => download.mutate(row)}>
                <Download size={14} />{download.isPending && download.variables.id === row.id ? '下载中…' : '下载备份'}
              </button>
            </div>
          ))}
        </div>
      )}
      <ConfirmDialog open={confirm} title="创建账套备份？" confirmLabel="确认创建"
        message="服务器将生成包含财务和账户数据的 ZIP 文件。备份会占用服务器磁盘空间，请妥善管理下载副本。"
        onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); create.mutate() }} />
    </main>
  )
}
