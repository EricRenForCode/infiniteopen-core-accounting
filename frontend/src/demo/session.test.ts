import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createDemoState } from './ledger'
import { demoActive, demoIdleMs, demoPeriodKey, endDemo, readDemo, saveDemo, startDemo } from './session'

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-06-01T00:00:00Z'))
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  endDemo()
  sessionStorage.clear()
  localStorage.clear()
})

describe('browser demo lifetime', () => {
  it('persists commits across reload, isolates returned objects and resets to the pristine seed', async () => {
    const seed = createDemoState()
    startDemo(seed)
    const changed = readDemo()!
    changed.vouchers.pop()
    changed.role = 'finance_manager'
    expect(readDemo()).toEqual(seed)
    saveDemo(changed)
    vi.resetModules()
    const afterReload = await import('./session')
    expect(afterReload.readDemo()).toEqual(changed)
    afterReload.startDemo(createDemoState())
    expect(afterReload.readDemo()).toEqual(seed)
  })

  it('rejects copied session storage in a different tab and clears only demo keys', () => {
    sessionStorage.setItem('accounting-work-period', 'formal')
    localStorage.setItem('access_token', 'formal')
    startDemo(createDemoState())
    sessionStorage.setItem(demoPeriodKey, 'demo')
    window.name = 'other-tab'
    expect(readDemo()).toBeNull()
    expect(window.name).toBe('other-tab')
    expect(Object.keys(sessionStorage)).toEqual(['accounting-work-period'])
    expect(localStorage.getItem('access_token')).toBe('formal')
  })

  it('does not let a background read or a late interaction revive an idle tab', () => {
    startDemo(createDemoState())
    vi.advanceTimersByTime(demoIdleMs - 1)
    expect(demoActive(true)).toBe(true)
    vi.advanceTimersByTime(demoIdleMs - 1)
    expect(readDemo()).not.toBeNull()
    vi.advanceTimersByTime(1)
    expect(demoActive(true)).toBe(false)
    expect(readDemo()).toBeNull()
    expect(sessionStorage.length).toBe(0)
  })

  it('keeps the previous role and ledger if a role change exceeds quota', () => {
    const seed = createDemoState()
    startDemo(seed)
    const owner = window.name
    const set = Storage.prototype.setItem
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
      if (key === 'accounting-demo-v1') throw new Error('quota')
      set.call(this, key, value)
    })
    expect(() => startDemo({ ...seed, role: 'finance_manager' }, { keepPeriod: true })).toThrow('无法保存')
    expect(window.name).toBe(owner)
    expect(readDemo()).toEqual(seed)
  })

  it('fails closed on malformed or inaccessible storage', () => {
    startDemo(createDemoState())
    sessionStorage.setItem('accounting-demo-activity', 'invalid timestamp')
    expect(readDemo()).toBeNull()
    startDemo(createDemoState())
    sessionStorage.setItem('accounting-demo-v1', 'invalid JSON')
    expect(readDemo()).toBeNull()
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    expect(() => startDemo(createDemoState())).toThrow('无法保存本次体验')
    expect(readDemo()).toBeNull()
  })
})
