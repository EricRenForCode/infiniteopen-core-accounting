import { DemoError, type DemoState } from './contract'

// A single, versioned snapshot makes each mutation atomic across all modules.
// Keep activity separate so scrolling does not repeatedly serialize the ledger.
const snapshot = 'accounting-demo-v1'
const activity = 'accounting-demo-activity'
const tabPrefix = 'accounting-demo-tab-'
export const demoPeriodKey = 'accounting-demo-period'
export const demoIdleMs = 30 * 60 * 1000

const storageError = () => new DemoError('无法保存本次体验，请检查浏览器的会话存储权限和剩余空间。', 507)

export function endDemo() {
  try {
    for (const key of [snapshot, activity, demoPeriodKey]) sessionStorage.removeItem(key)
  } catch {
    // Storage can be disabled after sign-in. Invalidate the tab binding anyway.
  }
  if (window.name.startsWith(tabPrefix)) window.name = ''
}

export function saveDemo(state: DemoState) {
  try {
    sessionStorage.setItem(snapshot, JSON.stringify({ tab: window.name, state }))
  } catch {
    throw storageError()
  }
}

export function startDemo(state: DemoState) {
  endDemo()
  // New tabs with an opener may receive a copy of sessionStorage. Bind it to
  // this browsing context across reloads, without putting an ID in the URL.
  window.name = tabPrefix + crypto.getRandomValues(new Uint32Array(4)).join('-')
  try {
    saveDemo(state)
    sessionStorage.setItem(activity, String(Date.now()))
  } catch {
    endDemo()
    throw storageError()
  }
}

export function demoActive(touch = false) {
  if (!window.name.startsWith(tabPrefix)) return false
  try {
    const now = Date.now()
    const idle = now - Number(sessionStorage.getItem(activity))
    if (idle < 0 || idle >= demoIdleMs || !sessionStorage.getItem(snapshot)) return false
    if (touch && idle > 1000) sessionStorage.setItem(activity, String(now))
    return true
  } catch {
    return false
  }
}

/** Each read gives the caller a private copy. Only a successful write can commit it. */
export function readDemo(): DemoState | null {
  if (demoActive()) {
    try {
      const { tab, state } = JSON.parse(sessionStorage.getItem(snapshot)!)
      if (tab === window.name && ['finance_staff', 'finance_manager'].includes(state.role)
        && Array.isArray(state.accounts) && Array.isArray(state.periods) && Array.isArray(state.vouchers)
        && Array.isArray(state.templates) && Array.isArray(state.documents)
        && state.opening && state.auxiliaries && state.extras) return state
    } catch {
      // A malformed or expired snapshot always returns to the demo entrance.
    }
  }
  endDemo()
  return null
}
