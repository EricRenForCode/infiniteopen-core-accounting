import type { AuxiliaryInput, AuxiliaryResult } from '@/features/vouchers/auxiliary'
import type { VoucherStatusType, VoucherSourceType, ReversalTypeValue } from '@/lib/constants'

export interface VoucherRejection {
  id: string
  reviewer_id: string
  reviewer_name: string
  reason: string
  rejected_at: string
}

export interface Voucher {
  id: string
  voucher_no: string
  date: string
  period_id: string
  attachments: number
  status: VoucherStatusType
  creator_id: string
  auditor_id: string | null
  posted_at: string | null
  source: VoucherSourceType
  ai_conversation?: Record<string, unknown>
  deleted_at?: string | null
  reversed_voucher_id?: string | null
  reversal_type?: ReversalTypeValue
  created_at: string
  updated_at: string
  rejections?: VoucherRejection[]
  entries?: VoucherEntry[]
}

export interface VoucherEntry {
  id: string
  voucher_id: string
  row_number: number
  account_id: string
  account?: AccountBrief
  summary: string
  debit_amount: string
  credit_amount: string
  quantity?: string
  price?: string
  auxiliaries?: AuxiliaryResult[]
}

export interface AccountBrief {
  id: string
  code: string
  name: string
  level: number
  type: string
  dc_type: string
}

export interface VoucherListParams {
  page?: number
  page_size?: number
  sort?: string
  order?: 'asc' | 'desc'
  date_from?: string
  date_to?: string
  status?: VoucherStatusType
  keyword?: string
  period_id?: string
}

export interface CreateVoucherRequest {
  submit_for_review?: boolean
  original_document_id?: string
  issue_date?: string | null
  confirm_date_change?: boolean
  date: string
  period_id: string
  attachments?: number
  entries: CreateEntryRequest[]
}

export interface CreateEntryRequest {
  row_number: number
  account_id: string
  summary: string
  debit_amount: string
  credit_amount: string
  quantity?: string | null
  price?: string | null
  auxiliaries?: AuxiliaryInput[]
}

export interface VoucherTemplate {
  id: string
  name: string
  description?: string
  entries: Omit<CreateEntryRequest, 'row_number'>[]
  created_at: string
  updated_at: string
}
