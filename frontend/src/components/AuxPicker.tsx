import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { auxiliaryOptions } from '@/lib/auxiliaryOptions'
import type { AuxTypeValue } from '@/lib/constants'
import { cn } from '@/lib/utils'
import { useUserStore } from '@/stores/userStore'

interface AuxPickerProps {
  auxType: AuxTypeValue
  value?: string
  onChange: (entityId: string, entityName: string) => void
  disabled?: boolean
  placeholder?: string
  className?: string
}

export function AuxPicker({
  auxType,
  value,
  onChange,
  disabled = false,
  placeholder,
  className,
}: AuxPickerProps) {
  const [search, setSearch] = useState('')
  const actor = useUserStore((s) => s.user?.id)
  const { data: entities = [], isLoading, isError, refetch } = useQuery({
    ...auxiliaryOptions(auxType, actor),
    retry: false,
  })

  if (isError) {
    return (
      <span role="alert" className="text-sm text-red-700">
        {auxType}档案加载失败
        <button type="button" className="ml-2 underline" onClick={() => void refetch()}>重试</button>
      </span>
    )
  }

  const selectedEntity = entities.find((e) => e.id === value)
  const unavailable = !selectedEntity && value && !isLoading
  const inactive = disabled || isLoading || !entities.length
  const searchable = entities.length > 20
  const term = searchable ? search.trim().toLowerCase() : ''
  const matches = term ? entities.filter((entity) =>
    entity.code?.toLowerCase().includes(term) || entity.name.toLowerCase().includes(term),
  ) : entities
  // Keep the current option mounted so narrowing the list never changes the voucher.
  const pinned = selectedEntity && !matches.includes(selectedEntity) ? selectedEntity : null

  return (
    <div className={cn('grid min-w-0 gap-1', className ?? 'w-full')}>
      {searchable && (
        <input
          type="search"
          aria-label={`搜索${auxType}编码或名称`}
          placeholder="搜索编码或名称"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          disabled={disabled}
          className="min-w-0 rounded border bg-background px-2 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-accent"
        />
      )}
      <select
        aria-label={`${auxType}辅助核算`}
        value={selectedEntity?.id ?? ''}
        onChange={(e) => {
          const entity = matches.find((en) => en.id === e.target.value)
          if (entity) {
            setSearch('')
            onChange(entity.id, entity.name)
          }
        }}
        disabled={inactive || !matches.length}
        className={cn(
          'min-w-0 rounded border px-2 py-1.5 text-xs bg-background',
          'focus:outline-none focus:ring-1 focus:ring-accent',
          inactive && 'opacity-50 cursor-not-allowed',
          !selectedEntity && 'text-muted-foreground',
        )}
      >
        <option value="" disabled>
          {isLoading ? '加载中...' : !entities.length ? `暂无启用的${auxType}档案`
            : unavailable ? '原档案不可用，请重新选择' : placeholder ?? `选择${auxType}...`}
        </option>
        {pinned && <option value={pinned.id}>已选 · {pinned.code && `${pinned.code} - `}{pinned.name}</option>}
        {matches.map((entity) => (
          <option key={entity.id} value={entity.id}>
            {entity.code && `${entity.code} - `}{entity.name}
          </option>
        ))}
      </select>
      {term && (
        <span role="status" className="text-xs text-muted-foreground">
          {matches.length ? `找到 ${matches.length} 项，请下拉选择` : '没有匹配的档案'}
        </span>
      )}
    </div>
  )
}
