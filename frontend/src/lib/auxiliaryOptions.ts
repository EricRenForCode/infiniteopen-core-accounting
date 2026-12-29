import { queryOptions } from '@tanstack/react-query'
import api from '@/lib/api'
import { AuxTypeApiPath, type AuxTypeValue } from '@/lib/constants'

interface AuxiliaryOption {
  id: string
  code: string | null
  name: string
}

export function auxiliaryOptions(type: AuxTypeValue, actor: string | undefined) {
  const category = AuxTypeApiPath[type]
  return queryOptions({
    // Archive edits already invalidate the ['auxiliaries', category] prefix.
    queryKey: ['auxiliaries', category, 'options', actor],
    staleTime: 60_000,
    queryFn: async ({ signal }) => {
      const choices: AuxiliaryOption[] = []
      let pages = 1
      for (let page = 1; page <= pages; page++) {
        const { data } = await api.get<{ items: AuxiliaryOption[]; pages: number }>(
          `/auxiliaries/${category}/options`,
          { params: { page, page_size: 100 }, signal },
        )
        choices.push(...data.items)
        pages = data.pages
      }
      return choices
    },
  })
}
