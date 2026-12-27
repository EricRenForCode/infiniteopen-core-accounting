import { Permissions, type Permission } from '@/lib/constants'
import type { User } from '@/types/user'
import { DemoError, type DemoState } from '../contract'

const staffPermissions: Permission[] = [
  'voucher:create', 'voucher:edit:own', 'voucher:delete:draft',
  'voucher:audit', 'voucher:unaudit', 'voucher:reverse', 'account:read', 'ledger:read', 'report:read', 'ai:use',
]

export function demoUser({ role }: Pick<DemoState, 'role'>): User {
  const manager = role === 'finance_manager'
  return {
    id: manager ? 'demo-manager' : 'demo-staff',
    username: manager ? 'demo_manager' : 'demo',
    display_name: manager ? '演示财务主管' : '演示会计',
    role_id: role,
    role_name: role,
    permissions: manager ? Permissions.filter(p => !p.startsWith('admin:')) : [...staffPermissions],
    is_enabled: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

export function requirePermission(state: DemoState, permission: Permission) {
  if (!demoUser(state).permissions.includes(permission)) {
    throw new DemoError('当前演示角色无操作权限，请切换至演示财务主管', 403)
  }
}
