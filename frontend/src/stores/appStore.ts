import { isDemo } from '@/demo/mode'
import { demoPeriodKey } from '@/demo/session'
import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'

interface PeriodSelection {
  userId?: string
  id: string
}

interface AppState {
  sidebarOpen: boolean
  toggleSidebar: () => void
  setSidebarOpen: (open: boolean) => void
  periodSelection: PeriodSelection | null
  setPeriodSelection: (selection: PeriodSelection) => void
}

export const useAppStore = create<AppState>()(persist((set) => ({
  sidebarOpen: !isDemo || !window.matchMedia?.('(max-width: 767px)').matches,
  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  periodSelection: null,
  setPeriodSelection: (periodSelection) => set({ periodSelection }),
}), {
  name: isDemo ? demoPeriodKey : 'accounting-work-period',
  storage: createJSONStorage(() => sessionStorage),
  partialize: ({ periodSelection }) => ({ periodSelection }),
}))
