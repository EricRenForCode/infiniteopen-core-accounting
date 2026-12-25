import { isAxiosError } from 'axios'
import api from '@/lib/api'

interface Duplicate {
  voucher_id: string
  voucher_no: string
  date: string
  reason: string
}

interface DuplicateResponse {
  error?: { code?: string, detail?: { matches?: Duplicate[] } }
}

// Keep the exact original payload (including date confirmation) for one retry.
// A new or changed set of active vouchers requires a fresh review.
export async function postWithDocumentReview<T>(url: string, body: object) {
  try {
    return await api.post<T>(url, body)
  } catch (error) {
    if (!isAxiosError<DuplicateResponse>(error) || error.response?.status !== 409) throw error
    const issue = error.response.data.error
    const matches = issue?.detail?.matches
    if (issue?.code !== 'DOCUMENT_DUPLICATE' || !matches?.length) throw error
    const existing = matches.map(m => `${m.date}　${m.voucher_no}（${m.reason}）`).join('\n')
    if (!window.confirm(`票据疑似重复，已关联以下凭证\n${existing}\n\n若为重复上传，请取消。仅在已逐笔核实、确需拆分入账时确认继续。`)) {
      throw error
    }
    return api.post<T>(url, {
      ...body,
      confirmed_duplicate_voucher_ids: matches.map(m => m.voucher_id),
    })
  }
}
