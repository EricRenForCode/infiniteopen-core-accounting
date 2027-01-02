import { isDemo } from '@/demo/mode'
import { VERSION_LABEL } from '@/lib/constants'
import { DemoRole } from '@/demo/DemoBar'
import { useAppStore } from '@/stores/appStore'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { useUserStore } from '@/stores/userStore'
import { formatPeriod } from '@/lib/utils'
import { Calendar, Menu, User } from 'lucide-react'
import { cn } from '@/lib/utils'
import { HelpMenu } from './HelpMenu'
import { WorkingPeriodPicker } from './WorkingPeriodPicker'

interface HeaderProps {
  className?: string
}

export function Header({ className }: HeaderProps) {
  const { periods, currentPeriod, periodId, selectPeriod, provisional, isLoading, isError } = useCurrentPeriod()
  const { user } = useUserStore()
  const { sidebarOpen, toggleSidebar } = useAppStore()

  return (
    <header
      className={cn(
        'relative flex shrink-0 items-center justify-between min-h-14 gap-1.5 px-2 sm:px-4 border-b bg-white',
        isDemo && 'max-[360px]:gap-0 max-[360px]:px-1',
        className,
      )}
    >
      {/* Left: Logo */}
      <div className="flex items-center gap-4">
        {isDemo && (
          <button aria-label="切换菜单" aria-expanded={sidebarOpen} className="p-1 md:hidden" onClick={toggleSidebar}>
            <Menu size={19} />
          </button>
        )}
        <h1 className={cn('text-lg font-bold text-primary', isDemo && 'hidden md:block')}>
          <span className="text-accent">Core</span><span className="max-sm:sr-only">Accounting</span>
        </h1>
        {!isDemo && <span className="hidden md:inline text-xs text-muted-foreground bg-gray-100 px-2 py-0.5 rounded">
          {VERSION_LABEL}
        </span>}
      </div>

      {/* Right: Period selector + Help + User */}
      <div className="flex items-center gap-1 max-[360px]:gap-0 md:gap-4 max-md:flex-1 max-md:flex-wrap max-md:justify-between">
        {/* Current Period */}
        {provisional && (
          <span role="status" className="text-xs text-amber-800 max-md:order-last max-md:w-full max-md:pb-1">
            前期未结，期初余额暂定
          </span>
        )}
        {currentPeriod && periods.some(p => p.year !== currentPeriod.year) ? (
          <WorkingPeriodPicker periods={periods} current={currentPeriod} onSelect={selectPeriod} />
        ) : (
          <label className="flex items-center gap-2 px-1 py-1.5 rounded-md border bg-gray-50 text-xs sm:px-3 sm:text-sm">
            <Calendar size={14} className="hidden sm:block text-muted-foreground" />
            <span className="hidden lg:inline text-muted-foreground">工作期间</span>
            <select
              aria-label="工作期间"
              className="font-medium bg-transparent"
              disabled={!periods.length}
              value={periodId}
              onChange={event => selectPeriod(event.target.value)}
            >
              {!periods.length && <option value="">
                {isLoading ? '加载中…' : isError ? '期间加载失败' : '暂无会计期间'}
              </option>}
              {periods.map(period => (
                <option key={period.id} value={period.id}>
                  {formatPeriod(period.year, period.month)}{period.status === 'closed' ? '（已结账）' : ''}
                </option>
              ))}
            </select>
          </label>
        )}

        <HelpMenu />

        {/* User Avatar + Role */}
        {isDemo ? <DemoRole /> : <div className="flex items-center gap-2 px-3 py-1.5 rounded-md hover:bg-gray-50 cursor-pointer text-sm">
          <div className="w-7 h-7 rounded-full bg-accent text-white flex items-center justify-center text-xs font-medium">
            <User size={14} />
          </div>
          <div className="hidden sm:block">
            <div className="text-sm font-medium leading-tight">
              {user?.display_name ?? '用户'}
            </div>
            <div className="text-xs text-muted-foreground leading-tight">
              {user?.role_name ?? ''}
            </div>
          </div>
        </div>}
      </div>
    </header>
  )
}
