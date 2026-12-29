import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AuxPicker } from '@/components/AuxPicker'
import { createDemoState, handleLedger } from '@/demo/ledger'
import type { AuxTypeValue } from '@/lib/constants'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ default: { get } }))

beforeEach(() => { get.mockReset() })

function showPicker(type: AuxTypeValue, value?: string) {
  const onChange = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AuxPicker auxType={type} value={value} onChange={onChange} />
    </QueryClientProvider>,
  )
  return onChange
}

it('单位超过 100 项时能选择第二页客户，后续页加载失败时不显示残缺清单且可重试', async () => {
  const items = Array.from({ length: 100 }, (_, i) => ({ id: String(i), code: 'C' + i, name: '客户' + i }))
  const first = { data: { items, pages: 2 } }
  get.mockResolvedValueOnce(first).mockRejectedValueOnce(new Error('网络异常'))
    .mockResolvedValueOnce(first)
    .mockResolvedValueOnce({ data: { items: [{ id: 'last', code: 'C100', name: '客户100' }], pages: 2 } })
  const onChange = showPicker('单位')
  expect(await screen.findByRole('alert')).toHaveTextContent('单位档案加载失败')
  expect(screen.queryByRole('combobox')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '重试' }))
  await screen.findByText('C100 - 客户100')
  expect(get.mock.calls.map(([url, config]) => [url, config.params])).toEqual(
    [1, 2, 1, 2].map(page => ['/auxiliaries/counterparties/options', { page, page_size: 100 }]),
  )
  const picker = screen.getByRole('combobox', { name: '单位辅助核算' })
  const search = screen.getByRole('searchbox', { name: '搜索单位编码或名称' })
  fireEvent.change(search, { target: { value: ' c100 ' } })
  expect(screen.queryByText('C1 - 客户1')).toBeNull()
  expect(screen.getByText('C100 - 客户100')).toBeInTheDocument()
  expect(onChange).not.toHaveBeenCalled()
  fireEvent.change(picker, { target: { value: 'last' } })
  expect(onChange).toHaveBeenCalledWith('last', '客户100')
  expect(search).toHaveValue('')
})

it('按名称筛选保留已选档案，搜不到时不清空或替换原值', async () => {
  const items = Array.from({ length: 21 }, (_, i) => ({ id: String(i), code: null, name: '研发项目' + i }))
  get.mockResolvedValueOnce({ data: { items, pages: 1 } })
  const onChange = showPicker('项目', '3')
  const search = await screen.findByRole('searchbox')
  const picker = screen.getByRole('combobox')
  fireEvent.change(search, { target: { value: '项目17' } })
  expect(screen.getByText('研发项目17')).toBeInTheDocument()
  expect(screen.queryByText('研发项目7')).toBeNull()
  expect(picker).toHaveValue('3')
  fireEvent.change(search, { target: { value: '无此档案' } })
  expect(screen.getByRole('status')).toHaveTextContent('没有匹配的档案')
  expect(picker).toBeDisabled()
  expect(picker).toHaveValue('3')
  fireEvent.change(search, { target: { value: '' } })
  expect(picker).toBeEnabled()
  expect(picker).toHaveValue('3')
  expect(screen.getByText('研发项目7')).toBeInTheDocument()
  expect(onChange).not.toHaveBeenCalled()
  expect(get).toHaveBeenCalledTimes(1)
})

it('没有启用档案时提示空列表', async () => {
  get.mockResolvedValueOnce({ data: { items: [], pages: 0 } })
  showPicker('项目')
  await screen.findByText('暂无启用的项目档案')
  expect(screen.getByRole('combobox')).toBeDisabled()
})

it.each(['部门', '个人', '单位', '项目'] as const)('演示制单人从%s中只看见启用项', async (type) => {
  const state = createDemoState()
  const [disabled, enabled] = state.auxiliaries[type]
  disabled.is_enabled = false
  get.mockImplementation(async (path, { params }) => ({
    data: handleLedger(state, { method: 'GET', path, params, body: null }),
  }))
  showPicker(type)
  await screen.findByText(enabled.code + ' - ' + enabled.name)
  expect(screen.queryByRole('searchbox')).toBeNull()
  expect(screen.queryByText(disabled.code + ' - ' + disabled.name)).toBeNull()
})

it('演示账套拒绝创建与上级类型不同的子科目', () => {
  const state = createDemoState()
  state.role = 'finance_manager'
  const create = (body: object) => handleLedger(state, { method: 'POST', path: '/accounts', params: {}, body })
  const parent = create({ code: '6699', name: '其他费用', type: 'expense', dc_type: 'D' }) as { id: string }
  expect(() => create({ code: '669901', name: '错误类别', parent_id: parent.id, type: 'asset', dc_type: 'D' }))
    .toThrow(/上级科目/)
})
