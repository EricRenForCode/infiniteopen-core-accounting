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
  sidebarOpen: true,
  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  periodSelection: null,
  setPeriodSelection: (periodSelection) => set({ periodSelection }),
}), {
  name: 'accounting-work-period',
  storage: createJSONStorage(() => sessionStorage),
  partialize: ({ periodSelection }) => ({ periodSelection }),
}))
