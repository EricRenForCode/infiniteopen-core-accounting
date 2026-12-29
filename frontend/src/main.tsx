import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider, createRouter } from '@tanstack/react-router'
import { routeTree } from './routeTree.tsx'
import api from './lib/api'
import { useUserStore } from './stores/userStore'
import type { Permission } from './lib/constants'
import { demoEnabled, isDemo, routerBase } from '@/demo/mode'
import { readDemo } from '@/demo/session'
import { demoUser } from '@/demo/ledger'
import './index.css'

// Restore existing sessions in all builds. Only local development uses the seeded login.
async function restoreSession() {
  if (isDemo) {
    const state = readDemo()
    if (state) useUserStore.getState().setUser(demoUser(state))
    return
  }
  const existingToken = localStorage.getItem('access_token')

  // If token exists, restore user from /auth/me (store is empty after refresh)
  if (existingToken) {
    try {
      const { data } = await api.get('/auth/me')
      useUserStore.getState().setUser({
        id: data.id,
        username: data.username,
        display_name: data.display_name,
        role_id: '',
        role_name: data.role,
        permissions: data.permissions as Permission[],
        is_enabled: data.is_enabled,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      })
      return
    } catch {
      if (existingToken === localStorage.getItem('access_token')) {
        localStorage.removeItem('access_token')
        localStorage.removeItem('refresh_token')
      }
    }
  }

  if (!import.meta.env.DEV || demoEnabled || sessionStorage.getItem('session_revoked')) return

  // No valid token — auto-login with dev credentials
  try {
    const { data } = await api.post('/auth/login', {
      username: 'admin',
      password: 'admin123',
    })
    localStorage.setItem('access_token', data.tokens.access_token)
    localStorage.setItem('refresh_token', data.tokens.refresh_token)
    useUserStore.getState().setUser({
      id: data.user.id,
      username: data.user.username,
      display_name: data.user.display_name,
      role_id: '',
      role_name: data.user.role,
      is_enabled: data.user.is_enabled,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      permissions: data.user.permissions as Permission[],
    })
  } catch (e) {
    console.error('[dev auto-login] failed', e)
  }
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30 * 1000,
      retry: isDemo ? false : 1,
      refetchOnWindowFocus: false,
    },
  },
})

if (isDemo) {
  // Existing report queries can stay fresh for minutes. Every successful
  // mutation, including a batch operation, invalidates the derived balances.
  api.interceptors.response.use(response => {
    if (response.config.method !== 'get') void queryClient.invalidateQueries()
    return response
  })
  // Never resurrect old React state after leaving or resetting a demo.
  window.addEventListener('pageshow', event => {
    if (event.persisted) window.location.reload()
  })
}

const router = createRouter({
  basepath: routerBase,
  routeTree,
  context: {
    queryClient,
    auth: { isAuthenticated: false, user: null },
  },
  defaultPreload: 'intent',
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}

restoreSession().finally(() => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
})
