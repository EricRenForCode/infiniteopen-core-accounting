export interface AuxEntity {
  id: string
  code: string
  name: string
  is_enabled: boolean
  created_at: string
}

export interface AuxLedgerRow {
  date: string
  voucher_id: string
  voucher_no: string
  account_code: string
  account_name: string
  summary: string
  debit: string
  credit: string
  balance: string
  account_balance: string
}

export interface AuxAccountBalance {
  account_id: string
  account_code: string
  account_name: string
  opening_balance: string
  closing_balance: string
}

export interface AuxLedgerResponse {
  entity: Pick<AuxEntity, 'id' | 'code' | 'name'>
  aux_type: string
  warning?: string | null
  start_period_id: string
  period_id: string
  opening_balance: string
  accounts: AuxAccountBalance[]
  rows: AuxLedgerRow[]
  total_debit: string
  total_credit: string
  closing_balance: string
}

export interface AgingBucket {
  label: string
  count: number
  movement_amount: string
  debit: string
  credit: string
  amount: string
}

export interface AgingResponse {
  entity: Pick<AuxEntity, 'id' | 'code' | 'name'>
  aux_type: string
  as_of_date: string
  basis: string
  buckets: AgingBucket[]
  total_count: number
  total_amount: string
}
