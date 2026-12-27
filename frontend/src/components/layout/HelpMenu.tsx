import { useEffect, useId, useRef, useState } from 'react'
import { BookOpen, CircleHelp, Download, ExternalLink } from 'lucide-react'

export function HelpMenu() {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const container = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)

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
        <a
          href="/help/user-guide.pdf"
          download="Core-Accounting-财务人员使用指南.pdf"
          onClick={() => setOpen(false)}
          className="flex items-center gap-2 rounded-md px-3 py-2.5 text-sm hover:bg-blue-50 focus-visible:bg-blue-50"
        >
          <Download size={16} /> 下载 PDF
        </a>
      </div>
    </div>
  )
}
