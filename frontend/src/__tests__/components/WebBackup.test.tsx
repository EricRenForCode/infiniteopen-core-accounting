import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import BackupPage from '@/features/admin/BackupPage'
import { useUserStore } from '@/stores/userStore'

function mount(authorized = true) {
  useUserStore.setState({ permissions: new Set(authorized ? ['admin:backup'] : []) })
  render(<QueryClientProvider client={new QueryClient()}><BackupPage /></QueryClientProvider>)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

it('does not list backups for an unauthorized visitor', () => {
  const get = vi.spyOn(api, 'get')
  mount(false)
  expect(screen.getByRole('alert')).toHaveTextContent('没有数据备份权限')
  expect(get).not.toHaveBeenCalled()
})

it('requests a confirmed backup once and downloads the exact authenticated ZIP', async () => {
  const item = { id: 'b', name: 'accounting-b.zip', size_bytes: 3, created_at: '2026-12-01T12:00:00Z' }
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ data: [] })
    .mockResolvedValueOnce({ data: [item] })
    .mockResolvedValueOnce({ data: new Blob(['zip'], { type: 'application/zip' }) })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: item })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const makeUrl = vi.fn(() => 'blob:backup')
  Object.defineProperty(URL, 'createObjectURL', { value: makeUrl, configurable: true })
  try {
    mount()
    expect(await screen.findByText('暂无网页备份')).toBeVisible()
    fireEvent.click(screen.getByText('创建备份'))
    fireEvent.click(screen.getByText('取消'))
    expect(post).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('创建备份'))
    fireEvent.click(screen.getByText('确认创建'))
    fireEvent.click(await screen.findByText('下载备份'))
    await waitFor(() => expect(click).toHaveBeenCalledOnce())
    expect(makeUrl).toHaveBeenCalledOnce()
    expect(post).toHaveBeenCalledOnce()
    expect(get).toHaveBeenLastCalledWith('/admin/backups/b/download', expect.objectContaining({ responseType: 'blob' }))
  } finally {
    Reflect.deleteProperty(URL, 'createObjectURL')
  }
})

it('explains a failed snapshot without publishing a download', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: [] })
  vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message: '原始票据缺失' } } } })
  mount()
  fireEvent.click(screen.getByText('创建备份'))
  fireEvent.click(screen.getByText('确认创建'))
  expect(await screen.findByRole('alert')).toHaveTextContent('原始票据缺失')
  expect(screen.queryByText('下载备份')).toBeNull()
})
