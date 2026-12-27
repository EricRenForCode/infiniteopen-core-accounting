/// <reference types="node" />
import { existsSync, readFileSync } from 'node:fs'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { HelpMenu } from '@/components/layout/HelpMenu'

const { mode, get } = vi.hoisted(() => ({ mode: { isDemo: false }, get: vi.fn() }))
vi.mock('@/demo/mode', () => mode)
vi.mock('@/lib/api', () => ({ default: { get } }))

afterEach(() => {
  mode.isDemo = false
  get.mockReset()
  vi.restoreAllMocks()
})

it('opens a separate web guide with local illustrations and no public PDF', () => {
  render(<HelpMenu />)
  const help = screen.getByRole('button', { name: '帮助' })
  expect(help).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
  fireEvent.click(help)

  const web = screen.getByRole<HTMLAnchorElement>('link', { name: /查看网页版/ })
  expect(web).toHaveAttribute('href', '/help/user-guide.html')
  expect(web).toHaveAttribute('target', '_blank')
  expect(web.relList.contains('noopener')).toBe(true)

  const html = readFileSync('public' + web.pathname, 'utf8')
  const guide = new DOMParser().parseFromString(html, 'text/html')
  expect(guide.title).toContain('财务人员使用指南')
  const images = guide.querySelectorAll('figure img')
  expect(images.length).toBeGreaterThan(0)
  for (const image of images) {
    const src = new URL(image.getAttribute('src')!, web.href)
    expect(src.origin).toBe(web.origin)
    expect(existsSync('public' + src.pathname), src.pathname).toBe(true)
  }
  expect(guide.querySelector('a[download], a[href$=".pdf"]')).toBeNull()
  expect(existsSync('public/help/user-guide.pdf')).toBe(false)
})

it('offers only online reading in demo mode', async () => {
  mode.isDemo = true
  render(<HelpMenu />)
  fireEvent.click(screen.getByRole('button', { name: '帮助' }))
  expect(screen.queryByText('下载 PDF')).toBeNull()
  expect(screen.getByRole('link', { name: /查看网页版/ })).toBeVisible()
  expect(screen.getByText('体验版仅支持在线阅读')).toBeVisible()
  expect(get).not.toHaveBeenCalled()
})

it('requests the PDF from the authenticated API and allows retry after failure', async () => {
  const user = userEvent.setup()
  const blob = new Blob(['%PDF-'], { type: 'application/pdf' })
  get.mockResolvedValueOnce({ data: new Blob(['error'], { type: 'text/html' }) })
    .mockResolvedValueOnce({ data: blob })
  const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:guide')
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<HelpMenu />)
  await user.click(screen.getByRole('button', { name: '帮助' }))
  const download = screen.getByRole('button', { name: '下载 PDF' })
  expect(get).not.toHaveBeenCalled()
  await user.click(download)
  expect(get).toHaveBeenCalledWith('/help/user-guide.pdf', expect.objectContaining({ responseType: 'blob' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('下载失败')
  expect(click).not.toHaveBeenCalled()
  await user.click(download)
  expect(createUrl).toHaveBeenCalledWith(blob)
  expect(click).toHaveBeenCalledOnce()
  expect(click.mock.contexts[0]).toHaveProperty('download', 'Core-Accounting-财务人员使用指南.pdf')
})

it('supports keyboard access, Escape, tabbing out and outside clicks', async () => {
  const user = userEvent.setup()
  render(<><HelpMenu /><button>其他操作</button></>)
  const help = screen.getByRole('button', { name: '帮助' })
  await user.tab()
  await user.keyboard('{Enter}')
  expect(help).toHaveAttribute('aria-expanded', 'true')
  await user.tab()
  expect(screen.getByRole('link', { name: /查看网页版/ })).toHaveFocus()
  await user.keyboard('{Escape}')
  expect(help).toHaveFocus()
  expect(help).toHaveAttribute('aria-expanded', 'false')
  await user.click(help)
  await user.tab()
  await user.tab()
  await user.tab()
  expect(screen.getByText('其他操作')).toHaveFocus()
  expect(help).toHaveAttribute('aria-expanded', 'false')
  await user.click(help)
  await user.click(document.body)
  expect(help).toHaveAttribute('aria-expanded', 'false')
})
