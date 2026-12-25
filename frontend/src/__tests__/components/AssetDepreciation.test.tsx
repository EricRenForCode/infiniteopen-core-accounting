import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useAppStore } from '@/stores/appStore'
import AssetList from '@/features/assets/AssetList'
import api from '@/lib/api'

const periods = [
  { id: 'jul', year: 2026, month: 7, status: 'open' },
  { id: 'jun', year: 2026, month: 6, status: 'open' },
  { id: 'may', year: 2026, month: 5, status: 'closed' },
]
const card = {
  id: 'asset-id', code: 'FA-1', name: '设备', category: '办公',
  status: 'in_use', purchase_amount: '1200.00', accumulated_depreciation: '300.00',
  net_value: '900.00', useful_life_months: 24, depreciation_method: 'straight',
}

afterEach(() => {
  useAppStore.setState({ periodSelection: null })
  vi.restoreAllMocks()
})

function renderCard(status: string, method = 'straight') {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods })
  const mock = vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/periods' ? { periods } : {
      items: [{ ...card, depreciation_status: status, depreciation_method: method }],
    },
  }))
  render(<QueryClientProvider client={client}><AssetList /></QueryClientProvider>)
  return mock
}

it('uses the earliest open period and disables charging a closed month', async () => {
  const post = vi.spyOn(api, 'post')
  const get = renderCard('available')
  expect(await screen.findByRole('button', { name: '计提折旧' })).toBeEnabled()
  const picker = screen.getByRole('combobox', { name: '折旧期间' })
  expect(picker).toHaveValue('jun')
  fireEvent.change(picker, { target: { value: 'may' } })
  const button = await screen.findByRole('button', { name: '计提折旧' })
  expect(get).toHaveBeenLastCalledWith('/fixed-assets', { params: { period_id: 'may', page: 1, page_size: 20 } })
  expect(button).toBeDisabled()
  fireEvent.click(button)
  expect(post).not.toHaveBeenCalled()
})

it('disables cards with an existing depreciation record', async () => {
  renderCard('recorded')
  expect(await screen.findByRole('button', { name: '已计提' })).toBeDisabled()
})

it('requires explicit legacy review and sends the checked balance and month count', async () => {
  const review = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
  const months = vi.spyOn(window, 'prompt').mockReturnValue('12')
  const post = vi.spyOn(api, 'post').mockRejectedValue({
    response: { data: { error: { message: '该资产本期已计提折旧' } } },
  })
  renderCard('legacy_review', 'sum_of_years')
  const button = await screen.findByRole('button', { name: '核对并计提' })
  fireEvent.click(button)
  expect(review).toHaveBeenCalledWith(expect.stringContaining('300.00'))
  expect(months).not.toHaveBeenCalled()
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(button)
  await waitFor(() => expect(post).toHaveBeenCalledWith('/fixed-assets/asset-id/depreciate', {
    period_id: 'jun', confirmed_legacy_accumulated: '300.00', confirmed_legacy_months: 12,
  }))
  expect(await screen.findByRole('alert')).toHaveTextContent('该资产本期已计提折旧')
})

it('prevents double submission while a charge is pending', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  let finish!: () => void
  const gate = new Promise<void>(resolve => { finish = resolve })
  const post = vi.spyOn(api, 'post').mockImplementation(async () => {
    await gate
    return { data: {} }
  })
  renderCard('available')
  const button = await screen.findByRole('button', { name: '计提折旧' })
  fireEvent.click(button)
  await waitFor(() => expect(button).toBeDisabled())
  fireEvent.click(button)
  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledWith('/fixed-assets/asset-id/depreciate', { period_id: 'jun' })
  finish()
  await waitFor(() => expect(button).toBeEnabled())
})

it('uses the selected open month and the entered date and proceeds for disposal', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
  renderCard('recorded')
  const button = await screen.findByRole('button', { name: '处置设备' })
  fireEvent.click(button)
  const date = screen.getByLabelText('处置日期')
  expect(date).toHaveAttribute('max', '2026-06-30')
  fireEvent.change(date, { target: { value: '2026-06-23' } })
  fireEvent.change(screen.getByLabelText('处置价款（元）'), { target: { value: '700.27' } })
  fireEvent.click(screen.getByRole('button', { name: '确认处置' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/fixed-assets/asset-id/dispose', {
    period_id: 'jun', disposal_date: '2026-06-23', disposal_amount: '700.27',
  }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  fireEvent.change(screen.getByRole('combobox', { name: '折旧期间' }), { target: { value: 'may' } })
  expect(await screen.findByRole('button', { name: '处置设备' })).toBeDisabled()
})

it('requires manual confirmation before filling a gap ahead of existing charges', async () => {
  vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
  renderCard('catch_up_review')
  const button = await screen.findByRole('button', { name: '核对并补提' })
  fireEvent.click(button)
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(button)
  await waitFor(() => expect(post).toHaveBeenCalledWith('/fixed-assets/asset-id/depreciate', {
    period_id: 'jun', confirm_catch_up: true,
  }))
})
