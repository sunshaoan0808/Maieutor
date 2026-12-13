import { memo, useCallback, useEffect, useRef, useState } from 'react'
import { tr, trf } from '../../../i18n'
import { materialFileUrl } from '../../../services/materialApi'
import { getReadingProgress, saveReadingProgress } from '../../../services/readerStateApi'
import { flattenToc, openEpub } from './epubZip'
import type { EPUB, EpubTocItem } from '../../../../vendor/foliate-js/epub.js'
import s from './epubReader.module.css'

/** iframe 内的排版基线：不继承 App 样式，所以自带一份。 */
const CONTENT_CSS = `
:root { color-scheme: light dark; }
html, body { margin: 0; padding: 0; }
body {
  padding: 20px 18px 40px;
  font: 16px/1.75 -apple-system, "PingFang SC", "Noto Serif SC", serif;
  color: #1f1f1f;
  background: #fdfdfb;
  -webkit-text-size-adjust: 100%;
  overflow-wrap: break-word;
}
img, svg, video { max-width: 100%; height: auto; }
h1, h2, h3 { line-height: 1.35; margin: 1.2em 0 0.6em; }
p { margin: 0 0 1em; }
a { color: #9a6b1f; }
blockquote { margin: 1em 0; padding: 0.2em 0 0.2em 14px; border-left: 3px solid rgba(0,0,0,0.14); color: #4a4a4a; }
::selection { background: rgba(255, 200, 90, 0.55); }
@media (prefers-color-scheme: dark) {
  body { color: #e6e1d8; background: #161615; }
  a { color: #d9a55a; }
  blockquote { border-left-color: rgba(255,255,255,0.2); color: #b8b2a8; }
}
`

export interface EpubRelocation {
  sectionIndex: number
  total: number
  href: string
  /** foliate 的章节基准 CFI，B3 用它存 reading_state */
  baseCfi: string | null
}

export interface EpubReaderProps {
  materialId: number
  title?: string
  initialSectionIndex?: number
  onRelocated?: (payload: EpubRelocation) => void
}

type Status = 'loading' | 'ready' | 'error'

export const EpubReader = memo(function EpubReader({
  materialId,
  title,
  initialSectionIndex = 0,
  onRelocated,
}: EpubReaderProps) {
  const frameRef = useRef<HTMLIFrameElement | null>(null)
  const bookRef = useRef<EPUB | null>(null)
  const [status, setStatus] = useState<Status>('loading')
  const [error, setError] = useState('')
  const [toc, setToc] = useState<Array<{ label: string; href: string; depth: number }>>([])
  const [sectionIndex, setSectionIndex] = useState(initialSectionIndex)
  const [total, setTotal] = useState(0)
  const [tocOpen, setTocOpen] = useState(false)
  const [sectionLabel, setSectionLabel] = useState('')

  // B3：进度落库（mode='epub'，offset 存 spine 序号）。localStorage 由上层兜底，
  // 这里只做跨设备同步；未登录或离线时静默失败，不影响阅读。
  const quoteRef = useRef('')
  const saveTimer = useRef<number | null>(null)
  const canSave = useRef(false)

  useEffect(() => {
    let cancelled = false
    canSave.current = false
    void getReadingProgress(materialId)
      .then((progress) => {
        if (cancelled) return
        // mode 为空说明后端还没认识 epub（旧版本白名单），此时 offset 只可能来自 EPUB 自己的写入
        if ((progress.mode === 'epub' || progress.mode == null) && progress.offset > 0) {
          setSectionIndex((current) => (progress.offset === current ? current : progress.offset))
        }
      })
      .catch(() => {
        /* 未登录 / 离线：沿用 localStorage 的初值 */
      })
      .finally(() => {
        if (!cancelled) canSave.current = true
      })
    return () => {
      cancelled = true
    }
  }, [materialId])

  // 章节数确定后把越界的位置拉回最后一节（书被替换时 offset 可能超出）
  useEffect(() => {
    if (total > 0) setSectionIndex((current) => Math.min(current, total - 1))
  }, [total])

  // 只有用户主动翻页才写进度。新设备首次打开时 sectionIndex 还停在 0，若在这里盲写
  // 会把服务端的续读位置抹成 0，所以持久化必须由动作驱动，而不是状态变化驱动。
  const persist = useCallback(
    (index: number) => {
      if (!canSave.current || total <= 0) return
      if (saveTimer.current !== null) window.clearTimeout(saveTimer.current)
      saveTimer.current = window.setTimeout(() => {
        saveTimer.current = null
        const percent = Math.round(((index + 1) / total) * 1000) / 10
        void saveReadingProgress(materialId, {
          offset: index,
          percent,
          chapter_title: sectionLabel || null,
          quote: quoteRef.current || null,
          mode: 'epub',
        }).catch(() => {
          /* 进度写失败不该打断阅读 */
        })
      }, 1200)
    },
    [materialId, total, sectionLabel],
  )

  useEffect(
    () => () => {
      if (saveTimer.current !== null) window.clearTimeout(saveTimer.current)
    },
    [],
  )

  // 打开：拿 zip → 解包 → foliate 解析 structure
  useEffect(() => {
    let cancelled = false
    setStatus('loading')
    setError('')

    const run = async () => {
      const response = await fetch(materialFileUrl(materialId))
      if (!response.ok) throw new Error(trf('读取 EPUB 失败（HTTP {0}）', [response.status]))
      const buffer = await response.arrayBuffer()
      const book = await openEpub(buffer)
      if (cancelled) return

      bookRef.current = book
      setTotal(book.sections.length)
      setToc(flattenToc(book.toc as EpubTocItem[] | undefined))
      setStatus('ready')
    }

    void run().catch((cause: unknown) => {
      if (cancelled) return
      setError(cause instanceof Error ? cause.message : String(cause))
      setStatus('error')
    })

    return () => {
      cancelled = true
      bookRef.current = null
    }
  }, [materialId])

  // 渲染当前章节到 iframe
  useEffect(() => {
    const book = bookRef.current
    const frame = frameRef.current
    if (status !== 'ready' || !book || !frame) return

    const index = Math.min(Math.max(sectionIndex, 0), book.sections.length - 1)
    const section = book.sections[index]
    if (!section) return

    let cancelled = false
    void section
      .createDocument()
      .then((doc) => {
        if (cancelled) return
        const target = frame.contentDocument
        if (!target) return
        target.open()
        target.write(`<!doctype html>${doc.documentElement.outerHTML}`)
        target.close()
        const style = target.createElement('style')
        style.textContent = CONTENT_CSS
        target.head.appendChild(style)
        // 章节标题：优先 nav 里的 label，其次 h1
        const heading = target.querySelector('h1, h2, h3')?.textContent?.trim()
        // 存一节开头正文，书换版本后可据此重新定位（与 text 模式同一套字段）
        quoteRef.current = (target.body?.innerText ?? '').replace(/\s+/g, ' ').trim().slice(0, 240)
        setSectionLabel(toc.find((item) => section.resolveHref(item.href) === section.id)?.label || heading || '')
        onRelocated?.({ sectionIndex: index, total: book.sections.length, href: section.id, baseCfi: section.cfi ?? null })
      })
      .catch((cause: unknown) => {
        if (cancelled) return
        setError(cause instanceof Error ? cause.message : String(cause))
        setStatus('error')
      })

    return () => {
      cancelled = true
    }
  }, [status, sectionIndex])

  const go = useCallback(
    (delta: number) => {
      const next = Math.min(Math.max(sectionIndex + delta, 0), Math.max(total - 1, 0))
      if (next === sectionIndex) return
      setSectionIndex(next)
      persist(next)
    },
    [persist, sectionIndex, total],
  )

  const jumpTo = useCallback((href: string) => {
    const book = bookRef.current
    if (!book) return
    // nav 里的 href 与 section.id 都相对 OPF 目录，多数情况下直接相等；
    // 少数书 nav 放在子目录，用结尾匹配兜底。
    const index = book.sections.findIndex(
      (item) => item.id === href || item.id.endsWith(`/${href}`) || item.id.endsWith(href),
    )
    const next = index >= 0 ? index : 0
    setSectionIndex(next)
    persist(next)
    setTocOpen(false)
  }, [persist])

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key === 'ArrowRight' || event.key === 'PageDown') {
        event.preventDefault()
        go(1)
      } else if (event.key === 'ArrowLeft' || event.key === 'PageUp') {
        event.preventDefault()
        go(-1)
      }
    },
    [go],
  )

  const heading = sectionLabel || title || ''
  const atEnd = sectionIndex >= total - 1

  return (
    <section className={s.wrap} onKeyDown={onKeyDown} tabIndex={0}>
      <header className={s.bar}>
        <button
          type="button"
          className={s.btn}
          onClick={() => setTocOpen((open) => !open)}
          disabled={status !== 'ready' || toc.length === 0}
          aria-expanded={tocOpen}
        >
          {tr('目录')}
        </button>
        <span className={s.title} title={heading}>
          {heading || tr('EPUB')}
        </span>
        {total > 0 ? (
          <span className={s.counter}>
            {sectionIndex + 1}/{total}
          </span>
        ) : null}
        <button type="button" className={s.btn} onClick={() => go(-1)} disabled={sectionIndex <= 0}>
          {tr('上一节')}
        </button>
        <button type="button" className={s.btn} onClick={() => go(1)} disabled={atEnd}>
          {tr('下一节')}
        </button>
      </header>

      {tocOpen && toc.length > 0 ? (
        <nav className={s.toc}>
          {toc.map((item, index) => {
            const active = item.href ? item.label === sectionLabel : false
            return (
              <button
                key={`${item.href}-${index}`}
                type="button"
                className={s.tocItem}
                style={{ paddingLeft: 8 + item.depth * 14 }}
                aria-current={active}
                onClick={() => jumpTo(item.href)}
              >
                {item.label}
              </button>
            )
          })}
        </nav>
      ) : null}

      {status === 'loading' ? <div className={s.state}>{tr('正在解析 EPUB…')}</div> : null}
      {status === 'error' ? <div className={s.state}>{error || tr('EPUB 打开失败')}</div> : null}
      <iframe
        ref={frameRef}
        className={s.page}
        title={title || tr('EPUB')}
        style={{ display: status === 'ready' ? undefined : 'none' }}
        sandbox="allow-same-origin"
      />
    </section>
  )
})

