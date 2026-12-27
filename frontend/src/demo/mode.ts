// Choose the transport once per document. Switching between demo and real login
// requires a full navigation, keeping caches and in-flight requests separate.
export const demoEnabled = import.meta.env.VITE_DEMO_MODE === 'true'
export const formalBase = '/formal'
export const isDemo = demoEnabled && !(
  window.location.pathname === formalBase || window.location.pathname.startsWith(formalBase + '/')
)
export const routerBase = demoEnabled && !isDemo ? formalBase : '/'

export function demoAdminAllowed(path: string) {
  return ['/admin/accounts', '/admin/periods'].includes(path.replace(/\/+$/, ''))
}
