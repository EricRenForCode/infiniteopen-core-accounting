import { useQuery } from '@tanstack/react-query'
import { useUserStore } from '@/stores/userStore'
import api from '@/lib/api'
import { AuxTypeApiPath, type AuxTypeValue } from '@/lib/constants'
import type { Account } from '@/types/account'
import type { AuxEntity } from '@/types/auxiliary'
import { path, type Template, type Capabilities } from './batch'

// Reloading immediately after a 50-file upload can exhaust the reverse proxy's burst.
// Apply to GET queries only. Never replay a preview, approval or other mutation.
export const readRetry = {
  retry(failures: number, error: unknown) {
    const status = (error as { response?: { status?: number } })?.response?.status
    return failures < 3 && (!status || [429, 502, 503, 504].includes(status))
  },
  retryDelay(attempt: number, error: unknown) {
    const headers = (error as { response?: { headers?: Record<string, string> } })?.response?.headers
    return Math.max(2 ** (attempt + 1), Number(headers?.['retry-after']) || 0) * 1000
  },
}

export function useCapabilities() {
  const maker = useUserStore((s) => (s.can('voucher:create') ? s.user?.id : null))
  return useQuery({
    queryKey: ['invoice-capabilities', maker],
    queryFn: async () => (await api.get<Capabilities>(path + '/capabilities')).data,
    enabled: !!maker,
    ...readRetry,
    staleTime: 30000,
  })
}

async function rows<T>(url: string) {
  const list: T[] = []
  for (let page = 1; ; page++) {
    const { data } = await api.get<{ items?: T[]; accounts?: T[]; total: number }>(url, {
      params: { page, page_size: 100 },
    })
    const next = data.items ?? data.accounts ?? []
    list.push(...next)
    if (!next.length || list.length >= data.total) return list
  }
}

export function useCatalog() {
  const actor = useUserStore((s) => s.user?.id)
  const accounts = useQuery({
    ...readRetry,
    queryKey: ['invoice-accounts', actor],
    queryFn: async () => {
      const all = await rows<Account>('/accounts')
      const parents = new Set(all.map((a) => a.parent_id))
      return all.filter((a) => a.is_enabled && !parents.has(a.id))
    },
  })
  const templates = useQuery({
    ...readRetry,
    queryKey: ['invoice-templates', actor],
    queryFn: async () => (await rows<Template>('/voucher-templates')).filter((t) => t.is_enabled),
  })
  return {
    accounts: accounts.data ?? [],
    templates: templates.data ?? [],
    failed: accounts.isError || templates.isError,
  }
}
export type Catalog = ReturnType<typeof useCatalog>

export function useEntities(type: AuxTypeValue) {
  const actor = useUserStore((s) => s.user?.id)
  return useQuery({
    queryKey: ['invoice-entities', actor, type],
    ...readRetry,
    queryFn: async () =>
      (await rows<AuxEntity>('/auxiliaries/' + AuxTypeApiPath[type])).filter((e) => e.is_enabled),
    staleTime: 60000,
  })
}
