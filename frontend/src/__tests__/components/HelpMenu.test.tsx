/// <reference types="node" />
import { existsSync, readFileSync } from 'node:fs'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import { HelpMenu } from '@/components/layout/HelpMenu'

it('opens the guide separately and downloads the same local PDF as the reader', () => {
  render(<HelpMenu />)
  const help = screen.getByRole('button', { name: '帮助' })
  expect(help).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
  fireEvent.click(help)

  const web = screen.getByRole<HTMLAnchorElement>('link', { name: /查看网页版/ })
  const pdf = screen.getByRole<HTMLAnchorElement>('link', { name: '下载 PDF' })
  expect(web).toHaveAttribute('href', '/help/user-guide.html')
  expect(web).toHaveAttribute('target', '_blank')
  expect(web.relList.contains('noopener')).toBe(true)
  expect(pdf).toHaveAttribute('href', '/help/user-guide.pdf')
  expect(pdf.download).toMatch(/使用指南\.pdf$/)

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
  const download = guide.querySelector('a[download]')!.getAttribute('href')!
  expect(new URL(download, web.href).href).toBe(pdf.href)
  expect(readFileSync('public' + pdf.pathname).subarray(0, 5).toString()).toBe('%PDF-')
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
