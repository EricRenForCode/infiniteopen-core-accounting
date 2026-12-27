import { useEffect, useState, type ReactNode } from 'react'
import { useLocation } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { LogOut, RotateCcw, UserRound } from 'lucide-react'
import { useUserStore } from '@/stores/userStore'
import { useAppStore } from '@/stores/appStore'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { createDemoState } from './ledger'
import { demoActive, readDemo, startDemo } from './session'

function exit() {
  useUserStore.getState().logout()
  window.location.replace('/login')
}

function useSwitchRole() {
  const role = useUserStore(s => s.user?.role_name)
  const client = useQueryClient()
  return function switchRole() {
    const state = readDemo()
    if (!state) return exit()
    state.role = role === 'finance_staff' ? 'finance_manager' : 'finance_staff'
    try {
      startDemo(state, { keepPeriod: true })
    } catch (error) {
      window.alert(error instanceof Error ? error.message : '角色切换失败')
      return
    }
    // Recreate page-local forms, period selection and permission checks.
    client.clear()
    window.location.reload()
  }
}

export function DemoRole() {
  const role = useUserStore(s => s.user?.role_name)
  const switchRole = useSwitchRole()
  return (
    <label className="flex items-center gap-1 rounded-md border bg-white px-1.5 py-1.5 text-xs text-primary sm:px-3 sm:text-sm">
      <UserRound size={15} className="hidden sm:block" />
      <span className="hidden text-muted-foreground lg:inline">切换角色</span>
      <select aria-label="切换演示角色" value={role} onChange={switchRole} className="cursor-pointer font-medium">
        <option value="finance_staff">演示会计</option>
        <option value="finance_manager">演示财务主管</option>
      </select>
    </label>
  )
}

export function DemoWorkspace({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const role = useUserStore(s => s.user?.role_name)
  const switchRole = useSwitchRole()
  if (role !== 'finance_staff') return children

  const managerOnly = /^\/(assets|cashier)(\/|$)/.test(pathname)
  const readOnly = /^\/(auxiliary|period|admin)(\/|$)/.test(pathname)
  if (!managerOnly && !readOnly) return children

  const section = pathname.startsWith('/assets') ? '固定资产' : '出纳管理'
  return (
    <>
      <section className="mx-5 mt-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-white px-4 py-3">
        <div>
          <h2 className="font-semibold text-primary">
            {managerOnly ? section + '需要主管权限' : '演示会计可以查看本页'}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {managerOnly ? '切换后即可查看和操作，当前账套和期间保持不变。' : '如需修改，请先切换角色。当前账套和期间保持不变。'}
          </p>
        </div>
        <button className="cursor-pointer rounded-md bg-primary px-3 py-2 text-sm text-white hover:bg-primary/90"
          onClick={switchRole}>切换至演示财务主管</button>
      </section>
      {!managerOnly && children}
    </>
  )
}

export function DemoBar() {
  const [resetOpen, setResetOpen] = useState(false)
  const client = useQueryClient()

  useEffect(() => {
    const narrow = window.matchMedia?.('(max-width: 767px)')
    if (!narrow) return
    const update = () => useAppStore.getState().setSidebarOpen(!narrow.matches)
    narrow.addEventListener('change', update)
    return () => narrow.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    function check(event?: Event) {
      if (!demoActive(!!event)) {
        event?.stopImmediatePropagation()
        client.clear()
        exit()
      }
    }
    const observe = () => check()
    let lastMovement = 0
    const recordActivity = (event: Event) => {
      if (event.type === 'pointermove' && Date.now() - lastMovement < 1000) return
      lastMovement = Date.now()
      check(event)
    }
    const events = ['pointerdown', 'pointermove', 'keydown', 'scroll', 'touchstart', 'click']
    events.forEach(event => window.addEventListener(event, recordActivity, { passive: true, capture: true }))
    document.addEventListener('visibilitychange', observe)
    const timer = window.setInterval(observe, 1000)
    return () => {
      events.forEach(event => window.removeEventListener(event, recordActivity, true))
      document.removeEventListener('visibilitychange', observe)
      window.clearInterval(timer)
    }
  }, [client])

  function reset() {
    try {
      startDemo(createDemoState())
      client.clear()
      window.location.replace('/dashboard')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : '恢复失败，请重新体验')
      setResetOpen(false)
    }
  }

  return (
    <aside aria-label="演示模式"
      className="flex shrink-0 items-center justify-between gap-2 border-b border-[#c8e2d9] bg-[#e8f5f0] px-3 py-1.5 text-xs text-[#165747] sm:px-5 sm:text-sm">
      <span className="flex items-center gap-2">
        <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[#178865]" />
        <strong className="font-semibold">演示模式</strong>
        <span className="hidden text-xs sm:inline">仅本次体验有效，闲置 30 分钟后清空</span>
      </span>
      <div className="flex items-center gap-4 sm:gap-6">
        <button className="flex cursor-pointer items-center gap-1.5 py-1 hover:underline" onClick={() => setResetOpen(true)}>
          <RotateCcw size={14} />恢复初始数据
        </button>
        <button className="flex cursor-pointer items-center gap-1.5 py-1 hover:underline" onClick={() => { client.clear(); exit() }}>
          <LogOut size={14} />退出体验
        </button>
      </div>
      <ConfirmDialog open={resetOpen} title="恢复初始数据？"
        message="本次体验的修改将被清空，重新回到示例账套。"
        confirmLabel="确认恢复" onConfirm={reset} onCancel={() => setResetOpen(false)} />
    </aside>
  )
}
