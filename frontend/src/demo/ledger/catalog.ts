import { auxiliaryEntity } from '@/features/vouchers/auxiliary'
import { AccountType, AuxType, AuxTypeApiPath, type AuxTypeValue } from '@/lib/constants'
import type { Account, AccountTreeNode } from '@/types/account'
import type { AuxEntity } from '@/types/auxiliary'
import type { DemoRequest, DemoState, DemoTemplate } from '../contract'
import { ensure, find, label, matches, page } from './common'
import { requirePermission } from './users'

function used(state: DemoState, id: string) {
  return state.opening[id] || state.vouchers.some(v => v.entries.some(e => e.account_id === id))
    || state.templates.some(t => t.entries.some(e => e.account_id === id))
    || !!state.extras['cash:' + id] || !!state.extras['bank:' + id]
}

function accountTree(accounts: Account[], parent: string | null): AccountTreeNode[] {
  return accounts.filter(a => a.parent_id === parent).map(a => ({ ...a, children: accountTree(accounts, a.id) }))
}

export function accounts(state: DemoState, { method, path, params, body }: DemoRequest) {
  const match = /^\/accounts(?:\/([^/]+))?$/.exec(path)
  if (!match) return
  const id = match[1]
  if (method === 'GET') {
    if (id && id !== 'tree') return find(state.accounts, id, '会计科目')
    const rows = state.accounts.filter(a => (!params.type || params.type === a.type)
      && (!params.is_enabled || params.is_enabled === String(a.is_enabled))
      && matches(params.search ?? params.keyword, a.code, a.name))
    if (id === 'tree') return { accounts: accountTree(rows, null), total_count: rows.length }
    const result = page(rows, params)
    return { ...result, accounts: result.items }
  }
  requirePermission(state, 'account:manage')
  const old = id ? find(state.accounts, id, '会计科目') : undefined
  const hasChildren = state.accounts.some(a => a.parent_id === id)
  if (method === 'DELETE' && old) {
    ensure(!hasChildren && !used(state, id), '该科目在凭证、期初余额、日记账、模板或下级科目中已使用', 409)
    state.accounts = state.accounts.filter(a => a !== old)
    return {}
  }
  if (!(method === 'POST' && !id || method === 'PUT' && old)) return
  const input = body as Partial<Account>
  const value = { ...old, ...input }
  const code = label(value.code, '科目编码', 32)
  const name = label(value.name, '科目名称')
  ensure(/^\d+(?:-\d+)*$/.test(code), '请使用数字科目编码')
  ensure(!state.accounts.some(a => a !== old && a.code === code), '科目编码已存在', 409)
  ensure(value.type && Object.values(AccountType).includes(value.type), '科目类别无效')
  ensure(value.dc_type === 'D' || value.dc_type === 'C', '科目方向无效')
  const parent = value.parent_id ? find(state.accounts, value.parent_id, '上级科目') : undefined
  if (parent) {
    ensure(parent.id !== id && parent.is_enabled && parent.type === value.type, '请检查上级科目')
    ensure(code.startsWith(parent.code) && !used(state, parent.id), '下级编码需以上级编码开头，已有业务的科目不能新增下级')
  }
  const aux = input.aux_types ?? (input.code ? [] : old?.aux_types ?? [])
  ensure(Array.isArray(aux) && aux.every(k => Object.values(AuxType).includes(k)) &&
    new Set(aux).size === aux.length, '辅助核算类型无效')
  const now = new Date().toISOString()
  const next: Account = {
    id: old?.id ?? crypto.randomUUID(), code, name, type: value.type, dc_type: value.dc_type,
    level: parent ? parent.level + 1 : 1, parent_id: parent?.id ?? null,
    is_enabled: value.is_enabled ?? true, is_cash: !!value.is_cash, is_quantity: !!value.is_quantity,
    quantity_unit: value.is_quantity ? label(value.quantity_unit, '计量单位') : undefined,
    aux_types: aux, created_at: old?.created_at ?? now, updated_at: now,
  }
  if (old) {
    if (hasChildren || used(state, id)) {
      ensure(code === old.code && old.type === next.type && old.dc_type === next.dc_type &&
        old.parent_id === next.parent_id && old.is_quantity === next.is_quantity &&
        old.is_cash === next.is_cash && JSON.stringify(old.aux_types) === JSON.stringify(aux),
      '已有业务或下级科目的核算方式不可变更', 409)
    }
    ensure(next.is_enabled || (!hasChildren && code !== '4103'), '请先处理下级科目，演示本年利润科目须启用')
    Object.assign(old, next)
    for (const v of state.vouchers) {
      for (const line of v.entries) if (line.account_id === id && line.account) line.account.name = name
    }
  } else {
    state.accounts.push(next)
    state.accounts.sort((a, b) => a.code.localeCompare(b.code))
  }
  return next
}

export function auxiliaries(state: DemoState, { method, path, params, body }: DemoRequest) {
  const match = /^\/auxiliaries\/([^/]+)(?:\/([^/]+))?$/.exec(path)
  if (!match) return
  const [, category, id] = match
  const kind = (Object.keys(AuxTypeApiPath) as AuxTypeValue[]).find(k => AuxTypeApiPath[k] === category)
  if (!kind) return
  const list = state.auxiliaries[kind]
  if (method === 'GET' && id === 'options') {
    requirePermission(state, 'voucher:create')
    return page(list.filter(a => a.is_enabled).sort((a, b) => a.code.localeCompare(b.code))
      .map(({ id, code, name }) => ({ id, code, name })), params)
  }
  if (method === 'GET' && !id) {
    return page(list.filter(a => matches(params.search, a.name, a.code) &&
      (!params.is_enabled || params.is_enabled === String(a.is_enabled))), params)
  }
  requirePermission(state, 'aux:manage')
  const existing = id ? find(list, id, '辅助档案') : undefined
  const links = state.vouchers.flatMap(v => v.entries.flatMap(e => e.auxiliaries))
    .filter(a => a.aux_type === kind && auxiliaryEntity(a)?.id === id)
  if (method === 'DELETE' && existing) {
    ensure(!links.length, '辅助档案已被凭证使用', 409)
    state.auxiliaries[kind] = list.filter(a => a !== existing)
    return {}
  }
  if (!(method === 'PUT' && existing || method === 'POST' && !id)) return
  const input = { ...existing, ...body as Partial<AuxEntity> }
  const code = label(input.code, '档案编码', 32)
  const name = label(input.name, '档案名称')
  ensure(!list.some(e => e !== existing && e.code === code), '档案编码已存在', 409)
  const item = { id: id ?? crypto.randomUUID(), code, name, is_enabled: input.is_enabled ?? true,
    created_at: existing?.created_at ?? new Date().toISOString() }
  if (existing) {
    Object.assign(existing, item)
    for (const link of links) auxiliaryEntity(link)!.name = name
  } else list.push(item)
  return item
}

export function templates(state: DemoState, { path, method, body, params }: DemoRequest) {
  const match = /^\/voucher-templates(?:\/([^/]+))?$/.exec(path)
  if (!match) return
  const id = match[1]
  const old = id ? find(state.templates, id, '凭证模板') : undefined
  if (method === 'GET') return old ?? page(state.templates, params)
  requirePermission(state, 'voucher:create')
  if (method === 'DELETE' && old) {
    state.templates = state.templates.filter(t => t !== old)
    return {}
  }
  if (!(method === 'POST' && !id || method === 'PUT' && old)) return
  const input = { ...old, ...body as Partial<DemoTemplate> }
  const name = label(input.name, '模板名称')
  ensure(input.entries && input.entries.length >= 2, '模板至少需要两行分录')
  const entries = input.entries.map(e => {
    // The form accepts a free-text key. Accept a visible code in addition to the local account ID.
    const account = state.accounts.find(a => a.id === e.account_id || a.code === e.account_id)
    ensure(account?.is_enabled && !state.accounts.some(a => a.parent_id === account.id), '请输入有效的末级科目编码或 ID')
    ensure(e.dc_side === 'debit' || e.dc_side === 'credit', '借贷方向无效')
    return { account_id: account.id, summary: e.summary?.trim() || name, dc_side: e.dc_side, auxiliaries: [] }
  })
  ensure(new Set(entries.map(e => e.dc_side)).size === 2, '模板需要同时包含借方和贷方')
  const item = { id: id ?? crypto.randomUUID(), name, category: input.category, description: input.description,
    is_enabled: input.is_enabled ?? true, entries }
  if (old) Object.assign(old, item)
  else state.templates.push(item)
  return item
}
