import type { VoucherStatusType } from '@/lib/constants'
import type { VoucherRejection, CreateVoucherRequest } from '@/types/voucher'
import type { AuxiliaryResult } from './auxiliary'
import { useQuery, useMutation, useQueryClient, keepPreviousData } from '@tanstack/react-query'
import api from '@/lib/api'

// ─── Types ───────────────────────────────────────────

export interface VoucherFilters {
  page?: number
  page_size?: number
  date_from?: string
  date_to?: string
  status?: string
  keyword?: string
  period_id?: string
  sort?: string
  order?: string
}

export interface VoucherEntry {
  id: string
  row_number: number
  account_id: string
  account: { id: string; code: string; name: string; dc_type: string; aux_types: string[]; is_quantity?: boolean } | null
  quantity?: string | null
  price?: string | null
  summary: string
  debit_amount: string
  credit_amount: string
  auxiliaries: AuxiliaryResult[]
}

export interface Voucher {
  id: string
  voucher_no: string
  date: string
  period_id: string
  attachments: number
  status: VoucherStatusType
  reversed_voucher_id?: string | null
  linked_document_ids?: string[]
  rejections: VoucherRejection[]
  creator_id: string
  creator_name: string | null
  auditor_id?: string | null
  auditor_name?: string | null
  posted_at?: string | null
  source: string
  entries: VoucherEntry[]
  created_at: string
  updated_at: string
}

export interface PaginatedVouchers {
  items: Voucher[]
  total: number
  page: number
  page_size: number
  pages: number
}

export type { CreateVoucherRequest }
export type UpdateVoucherRequest = Partial<Omit<CreateVoucherRequest, 'period_id' | 'original_document_id' | 'issue_date' | 'confirm_date_change'>>

export function voucherError(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { detail?: unknown; error?: { message?: string } } } })?.response?.data
  if (data?.error?.message) return data.error.message
  return typeof data?.detail === 'string' ? data.detail : fallback
}

export function useVoucherSaved() {
  const queryClient = useQueryClient()
  return (voucher: Voucher) => {
    // Do not let an older in-flight GET overwrite a successful transition.
    void queryClient.cancelQueries({ queryKey: ['voucher', voucher.id] })
    queryClient.setQueryData(['voucher', voucher.id], voucher)
    for (const key of ['vouchers', 'period-check', 'dashboard-summary']) {
      queryClient.invalidateQueries({ queryKey: [key] })
    }
  }
}

// ─── Queries ─────────────────────────────────────────

export function useVouchers(filters: VoucherFilters = {}) {
  return useQuery<PaginatedVouchers>({
    queryKey: ['vouchers', filters],
    staleTime: 0,
    queryFn: async () => {
      const params: Record<string, string | number> = {
        page: filters.page || 1,
        page_size: filters.page_size || 20,
      }
      if (filters.date_from) params.date_from = filters.date_from
      if (filters.date_to) params.date_to = filters.date_to
      if (filters.status) params.status = filters.status
      if (filters.keyword) params.keyword = filters.keyword
      if (filters.period_id) params.period_id = filters.period_id
      if (filters.sort) params.sort = filters.sort
      if (filters.order) params.order = filters.order
      const { data } = await api.get<PaginatedVouchers>('/vouchers', { params })
      return data
    },
    placeholderData: keepPreviousData,
  })
}

export function useVoucher(id: string) {
  return useQuery<Voucher>({
    queryKey: ['voucher', id],
    staleTime: 0,
    queryFn: async () => {
      const { data } = await api.get<Voucher>(`/vouchers/${id}`)
      return data
    },
    enabled: !!id,
  })
}

// ─── Mutations ───────────────────────────────────────

export function useCreateVoucher() {
  const onSuccess = useVoucherSaved()
  return useMutation({
    mutationFn: async (body: CreateVoucherRequest) => {
      const { data } = await api.post<Voucher>('/vouchers', body)
      return data
    },
    onSuccess,
  })
}

export function useUpdateVoucher() {
  const onSuccess = useVoucherSaved()
  return useMutation({
    mutationFn: async ({ id, body }: { id: string; body: UpdateVoucherRequest }) => {
      const { data } = await api.put<Voucher>(`/vouchers/${id}`, body)
      return data
    },
    onSuccess,
  })
}

export function useDeleteVoucher() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      await api.delete(`/vouchers/${id}`)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['vouchers'] })
    },
  })
}

export function useBatchApprove() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (ids: string[]) => {
      // Approve each voucher individually since there's no batch endpoint yet
      const results = await Promise.allSettled(
        ids.map((id) => api.post(`/vouchers/${id}/audit`)),
      )
      const failed = results.filter((r) => r.status === 'rejected')
      if (failed.length > 0) {
        throw new Error(`${failed.length}/${ids.length} 个凭证审核失败`)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['vouchers'] })
    },
  })
}

export function useBatchPost() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (ids: string[]) => {
      const results = await Promise.allSettled(
        ids.map((id) => api.post(`/vouchers/${id}/post`)),
      )
      const failed = results.filter((r) => r.status === 'rejected')
      if (failed.length > 0) {
        throw new Error(`${failed.length}/${ids.length} 个凭证记账失败`)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['vouchers'] })
    },
  })
}

function useTransition(action: 'audit' | 'unaudit' | 'submit') {
  const onSuccess = useVoucherSaved()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.post<Voucher>('/vouchers/' + id + '/' + action)
      return data
    },
    onSuccess,
  })
}

export function useAuditVoucher() {
  return useTransition('audit')
}

export function useUnauditVoucher() {
  return useTransition('unaudit')
}

export function useSubmitVoucher() {
  return useTransition('submit')
}

export function useRejectVoucher() {
  const onSuccess = useVoucherSaved()
  return useMutation({
    mutationFn: async ({ id, reason }: { id: string; reason: string }) => {
      const { data } = await api.post<Voucher>('/vouchers/' + id + '/reject', { reason })
      return data
    },
    onSuccess,
  })
}
