import type { AuxTypeValue } from '@/lib/constants'

const fields = {
  部门: 'department',
  个人: 'individual',
  单位: 'counterparty',
  项目: 'project',
} as const satisfies Record<AuxTypeValue, string>

type Field = (typeof fields)[AuxTypeValue]
type Entity = { id: string; name: string }
export type AuxiliaryResult = { id: string; aux_type: AuxTypeValue }
  & Partial<Record<Field, Entity | null>>
export type AuxiliaryInput = { aux_type: AuxTypeValue }
  & Partial<Record<`${Field}_id`, string>>

export function auxiliaryInput(kind: AuxTypeValue, id: string): AuxiliaryInput {
  return { aux_type: kind, [`${fields[kind]}_id`]: id }
}

export function auxiliaryEntity(aux: AuxiliaryResult) {
  return aux[fields[aux.aux_type]]
}

export function auxiliaryName(aux: AuxiliaryResult): string {
  const entity = auxiliaryEntity(aux)
  return entity?.name || entity?.id || '—'
}
