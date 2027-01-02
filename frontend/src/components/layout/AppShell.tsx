import { isDemo } from '@/demo/mode'
import { VERSION_LABEL } from '@/lib/constants'
import { DemoBar, DemoWorkspace } from '@/demo/DemoBar'
import { PeriodReviewReturn } from '@/features/period/PeriodChecklist'
import { Outlet } from '@tanstack/react-router'
import { Sidebar } from './Sidebar'
import { Header } from './Header'
import { IdleLogout } from '@/components/IdleLogout'
import { AIChatPanel } from '@/components/AIChatPanel'

export function AppShell() {
  return (
    <div className="flex flex-col h-dvh overflow-hidden bg-background">
      {isDemo ? <DemoBar /> : <IdleLogout />}

      {/* Header */}
      <Header />

      <div className="relative flex flex-1 overflow-hidden">
        {/* Sidebar */}
        <Sidebar />

        {/* Main content */}
        <main
          className={isDemo ? 'flex-1 overflow-y-auto pb-16' : 'flex-1 overflow-y-auto'}
          style={{
            marginLeft: 0,
          }}
        >
          <PeriodReviewReturn />
          {isDemo ? <DemoWorkspace><Outlet /></DemoWorkspace> : <Outlet />}
        </main>
      </div>

      {/* Global AI assistant (bottom-right floating panel) */}
      <AIChatPanel />

      {/* Status Bar */}
      <footer className="flex items-center justify-between h-6 px-4 border-t bg-gray-50 text-xs text-muted-foreground">
        <span>{isDemo ? '演示账套 · 仅当前标签页' : '在线'}</span>
        <span>CoreAccounting {VERSION_LABEL}</span>
        <span>{new Date().toLocaleDateString('zh-CN')}</span>
      </footer>
    </div>
  )
}
