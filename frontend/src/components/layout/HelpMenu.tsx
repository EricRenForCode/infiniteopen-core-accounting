import { useEffect, useId, useRef, useState } from 'react'
import { BookOpen, CircleHelp, Download, ExternalLink } from 'lucide-react'
import { isDemo } from '@/demo/mode'
import api from '@/lib/api'

export function HelpMenu() {
  const [open, setOpen] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const [failed, setFailed] = useState(false)
  const panelId = useId()
  const container = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)

  async function downloadGuide() {
    if (isDemo || downloading) return
    setDownloading(true)
    setFailed(false)
    try {
      const { data } = await api.get<Blob>('/help/user-guide.pdf', {
        responseType: 'blob',
        timeout: 60000,
      })
      if (data.type !== 'application/pdf' || !data.size) throw new Error('Invalid PDF response')
      const url = URL.createObjectURL(data)
      const link = document.createElement('a')
      link.href = url
      link.download = 'Core-Accounting-财务人员使用指南.pdf'
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      setOpen(false)
    } catch {
      setFailed(true)
    } finally {
      setDownloading(false)
    }
  }

  useEffect(() => {
    if (!open) return

    function closeOutside(event: PointerEvent) {
      if (!container.current?.contains(event.target as Node)) setOpen(false)
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      setOpen(false)
      button.current?.focus()
    }

    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  return (
    <div
      ref={container}
      className="shrink-0 sm:relative"
      onBlur={event => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <button
        ref={button}
        type="button"
        aria-label="帮助"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        className="flex h-9 items-center gap-1.5 rounded-md px-2 text-sm text-primary hover:bg-gray-100 aria-expanded:bg-blue-50"
      >
        <CircleHelp size={18} />
        <span className="hidden lg:inline">帮助</span>
      </button>
      <div
        id={panelId}
        hidden={!open}
        className="absolute right-2 top-full z-40 w-56 rounded-lg border bg-white p-1.5 shadow-lg sm:right-0 sm:mt-2"
      >
        <p className="px-3 py-2 text-xs font-medium text-muted-foreground">财务人员使用指南</p>
        <a
          href="/help/user-guide.html"
          target="_blank"
          rel="noopener noreferrer"
          onClick={() => setOpen(false)}
          className="flex items-center gap-2 rounded-md px-3 py-2.5 text-sm hover:bg-blue-50 focus-visible:bg-blue-50"
        >
          <BookOpen size={16} /> 查看网页版
          <ExternalLink size={14} className="ml-auto text-muted-foreground" />
          <span className="sr-only">（新标签页打开）</span>
        </a>
        {isDemo ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">体验版仅支持在线阅读</p>
        ) : (
          <button
            type="button"
            disabled={downloading}
            onClick={downloadGuide}
            className="flex w-full items-center gap-2 rounded-md px-3 py-2.5 text-sm hover:bg-blue-50 focus-visible:bg-blue-50 disabled:opacity-60"
          >
            <Download size={16} /> {downloading ? '正在下载…' : '下载 PDF'}
          </button>
        )}
        {failed && <p role="alert" className="px-3 py-2 text-xs text-red-700">下载失败，请重试或查看网页版。</p>}
      </div>
    </div>
  )
}
