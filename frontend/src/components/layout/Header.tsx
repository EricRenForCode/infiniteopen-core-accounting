import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { useUserStore } from '@/stores/userStore'
import { formatPeriod } from '@/lib/utils'
import { Calendar, User } from 'lucide-react'
import { cn } from '@/lib/utils'

interface HeaderProps {
  className?: string
}

export function Header({ className }: HeaderProps) {
  const { periods, periodId, selectPeriod, provisional, isLoading, isError } = useCurrentPeriod()
  const { user } = useUserStore()

  return (
    <header
      className={cn(
        'flex items-center justify-between h-14 px-4 border-b bg-white',
        className,
      )}
    >
      {/* Left: Logo */}
      <div className="flex items-center gap-4">
        <h1 className="text-lg font-bold text-primary">
          <span className="text-accent">Core</span>Accounting
        </h1>
        <span className="text-xs text-muted-foreground bg-gray-100 px-2 py-0.5 rounded">
          v1
        </span>
      </div>

      {/* Right: Period selector + User */}
      <div className="flex items-center gap-4">
        {/* Current Period */}
        {provisional && (
          <span role="status" className="text-xs text-amber-800">前期未结，期初余额暂定</span>
        )}
        <label className="flex items-center gap-2 px-3 py-1.5 rounded-md border bg-gray-50 text-sm">
          <Calendar size={14} className="text-muted-foreground" />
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

        {/* User Avatar + Role */}
        <div className="flex items-center gap-2 px-3 py-1.5 rounded-md hover:bg-gray-50 cursor-pointer text-sm">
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
        </div>
      </div>
    </header>
  )
}
