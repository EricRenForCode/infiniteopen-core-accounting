import { PeriodReviewReturn } from '@/features/period/PeriodChecklist'
import { Outlet } from '@tanstack/react-router'
import { Sidebar } from './Sidebar'
import { Header } from './Header'
import { IdleLogout } from '@/components/IdleLogout'
import { AIChatPanel } from '@/components/AIChatPanel'

export function AppShell() {
  return (
    <div className="flex flex-col h-screen overflow-hidden bg-background">
      {/* Idle auto-logout (10 min) */}
      <IdleLogout />

      {/* Header */}
      <Header />

      <div className="flex flex-1 overflow-hidden">
        {/* Sidebar */}
        <Sidebar />

        {/* Main content */}
        <main
          className="flex-1 overflow-y-auto"
          style={{
            marginLeft: 0,
          }}
        >
          <PeriodReviewReturn />
          <Outlet />
        </main>
      </div>

      {/* Global AI assistant (bottom-right floating panel) */}
      <AIChatPanel />

      {/* Status Bar */}
      <footer className="flex items-center justify-between h-6 px-4 border-t bg-gray-50 text-xs text-muted-foreground">
        <span>在线</span>
        <span>CoreAccounting v1.0</span>
        <span>{new Date().toLocaleDateString('zh-CN')}</span>
      </footer>
    </div>
  )
}
