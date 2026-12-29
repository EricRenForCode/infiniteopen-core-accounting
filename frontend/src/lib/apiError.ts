import type { AxiosError } from 'axios'
import type { ApiError } from '@/types/api'

export function apiErrorMessage(error: unknown, fallback: string) {
  const data = (error as AxiosError<ApiError & { detail?: unknown }> | null)?.response?.data
  return data?.error?.message || (typeof data?.detail === 'string' ? data.detail : fallback)
}
