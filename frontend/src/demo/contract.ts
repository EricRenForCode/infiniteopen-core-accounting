import type { OriginalDocument } from '@/features/documents/useOriginalDocuments'
import type { AuxiliaryInput } from '@/features/vouchers/auxiliary'
import type { Voucher } from '@/features/vouchers/useVouchers'
import type { AuxTypeValue } from '@/lib/constants'
import type { Account } from '@/types/account'
import type { AuxEntity } from '@/types/auxiliary'
import type { Period } from '@/types/period'

/** Normalized request with uppercase verb, path relative to /api/v1 and decoded parameters. */
export type DemoRequest = {
  method: string
  path: string
  params: Record<string, string>
  body: unknown
}

export interface DemoTemplate {
  id: string
  name: string
  description?: string
  category?: string
  entries: Array<{
    account_id: string
    summary: string
    dc_side: 'debit' | 'credit'
    auxiliaries: AuxiliaryInput[]
  }>
  is_enabled: boolean
}

/** All fields must round-trip through JSON. Money in opening is signed cents (debit positive). */
export interface DemoState {
  role: 'finance_staff' | 'finance_manager'
  accounts: Account[]
  periods: Period[]
  vouchers: Voucher[]
  opening: Record<string, number>
  auxiliaries: Record<AuxTypeValue, AuxEntity[]>
  templates: DemoTemplate[]
  documents: OriginalDocument[]
  extras: Record<string, unknown>
}

export class DemoError extends Error {
  readonly status: number
  readonly code: string
  readonly detail?: Record<string, number>

  constructor(message: string, status = 400, code = 'DEMO_ERROR', detail?: Record<string, number>) {
    super(message)
    this.name = 'DemoError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}
