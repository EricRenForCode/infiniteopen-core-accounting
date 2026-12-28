import api from '@/lib/api'
import { isDemo } from '@/demo/mode'
import { errorText, path, type Batch } from './batch'

export const accepted = '.jpg,.jpeg,.png,.pdf'
export function fileError(files: File[]) {
  if (files.length > 50) return '每批最多 50 张，请拆成多个批次'
  for (const file of files) {
    if (!/\.(jpe?g|png|pdf)$/i.test(file.name)) return file.name + ' 格式不支持'
    if (!file.size) return file.name + ' 是空文件'
    if (file.name.length > 255) return '文件名过长，请缩短后上传'
  }
}

export function manifest(files: File[]) {
  // Keys are scoped to this batch, independent of duplicate file names.
  return files.map((file, index) => ({ client_file_id: 'slot-' + index, file_name: file.name }))
}

async function putFile(url: string, file: File, signal: AbortSignal) {
  const form = new FormData()
  form.append('file', file)
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted()
    try {
      await api.put(url, form, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
        signal,
      })
      return
    } catch (e) {
      const response = (e as { response?: { status?: number; headers?: Record<string, string> } }).response
      if (signal.aborted || attempt >= 3 || (response && ![429, 502, 503, 504].includes(response.status ?? 0)))
        throw e
      const retryAfter = Number(response?.headers?.['retry-after']) || 0
      await new Promise((resolve) =>
        setTimeout(resolve, Math.max(retryAfter, 2 ** attempt) * 1000 + Math.random() * 500),
      )
    }
  }
}

/** Only retry the original slot. Do not assume a lost response means a missing upload. */
export async function uploadFiles(
  batch: Batch,
  files: Map<string, File>,
  signal: AbortSignal,
  onReceived: (id: string) => void,
) {
  if (isDemo) throw new Error('演示模式禁止上传')
  const queue = batch.items.filter((i) => i.status === 'pending' && files.has(i.client_file_id))
  const errors: Record<string, string> = {}
  async function next() {
    while (queue.length && !signal.aborted) {
      const item = queue.shift()!
      const key = item.client_file_id
      try {
        await putFile(path + '/' + batch.id + '/files/' + key, files.get(key)!, signal)
        onReceived(key)
      } catch (e) {
        errors[key] = errorText(e)
      }
    }
  }
  await Promise.all([next(), next()])
  signal.throwIfAborted()
  const url = path + '/' + batch.id
  const { data } = await api.get<Batch>(url, { signal })
  if (data.status === 'uploading' && data.items.every((i) => i.document_id)) {
    return { batch: (await api.post<Batch>(url + '/finalize', {}, { signal })).data, errors: {} }
  }
  return { batch: data, errors }
}
