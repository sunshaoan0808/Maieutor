import { memo, useCallback, useEffect, useRef, useState } from 'react'
import { tr, trf } from '../../../i18n'
import { materialFileUrl } from '../../../services/materialApi'
import { getReadingProgress, saveReadingProgress } from '../../../services/readerStateApi'
import { parseLocator } from '../readerLocator'
import { flattenToc, openEpub } from './epubZip'
import { paintHighlights, readSelection, supportsHighlights } from './epubMarks'
import type { EpubMarkPaint, EpubSelection } from './epubMarks'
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
/* 高亮底色：按颜色分组注册（见 epubMarks.ts） */
::highlight(material-marks-amber) { background-color: rgba(255, 196, 60, 0.42); }
::highlight(material-marks-green) { background-color: rgba(86, 200, 130, 0.36); }
::highlight(material-marks-blue) { background-color: rgba(90, 160, 255, 0.34); }
::highlight(material-marks-pink) { background-color: rgba(255, 120, 180, 0.32); }
::highlight(material-marks-purple) { background-color: rgba(170, 130, 255, 0.32); }
::highlight(material-marks-red) { background-color: rgba(255, 110, 100, 0.32); }
@media (prefers-color-scheme: dark) {
  body { color: #e6e1d8; background: #161615; }
  a { color: #d9a55a; }
  blockquote { border-left-color: rgba(255,255,255,0.2); color: #b8b2a8; }
  ::highlight(material-marks-amber) { background-color: rgba(255, 196, 60, 0.3); }
  ::highlight(material-marks-green) { background-color: rgba(86, 200, 130, 0.26); }
  ::highlight(material-marks-blue) { background-color: rgba(90, 160, 255, 0.26); }
  ::highlight(material-marks-pink) { background-color: rgba(255, 120, 180, 0.26); }
  ::highlight(material-marks-purple) { background-color: rgba(170, 130, 255, 0.26); }
  ::highlight(material-marks-red) { background-color: rgba(255, 110, 100, 0.26); }
}
`

export interface EpubRelocation {
  sectionIndex: number
  total: number
  href: string
  /** foliate 的章节基准 CFI */
  baseCfi: string | null
}

/** 当前停驻位置：spine 序号 + 章节内滚动比例 + 章节内 CFI（可能为空）。 */
export interface EpubLocation {
  spine: number
  fraction: number
  cfi: string | null
}

export interface EpubJumpTarget {
  spine: number
  cfi?: string | null
  fraction?: number
}

export type { EpubSelection } from './epubMarks'

export interface EpubReaderProps {
  materialId: number
  title?: string
  initialSectionIndex?: number
  /** 首屏要在章节内滚到的比例（续读断点） */
  initialFraction?: number
  /** 本章的高亮（父级已按 locator 过滤好） */
  marks?: EpubMarkPaint[]
  /** EpubReader 持续写入当前位置，父级点「书签」时读它 */
  locationRef?: React.MutableRefObject<EpubLocation>
  /** 父级要求跳转（书签/批注定位）；处理完回调 onJumped */
  jumpTarget?: EpubJumpTarget | null
  onJumped?: () => void
  onRelocated?: (payload: EpubRelocation) => void
  onSelect?: (selection: EpubSelection) => void
  /** 一次性提示（如浏览器不支持高亮） */
  onNotice?: (text: string) => void
}

type Status = 'loading' | 'ready' | 'error'

export const EpubReader = memo(function EpubReader({
  materialId,
  title,
  initialSectionIndex = 0,
  initialFraction = 0,
  marks,
  locationRef,
  jumpTarget,
  onJumped,
  onRelocated,
  onSelect,
  onNotice,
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

  // B3：进度落库（mode='epub'，offset 存 spine 序号，locator 存章节内位置）。
  const quoteRef = useRef('')
  const fractionRef = useRef(initialFraction)
  const cfiRef = useRef<string | null>(null)
  const saveTimer = useRef<number | null>(null)
  const canSave = useRef(false)
  const warnedScheme = useRef(false)

  useEffect(() => {
    let cancelled = false
    canSave.current = false
    void getReadingProgress(materialId)
      .then((progress) => {
        if (cancelled) return
        if ((progress.mode === 'epub' || progress.mode == null) && progress.offset > 0) {
          setSectionIndex((current) => (progress.offset === current ? current : progress.offset))
        }
        const locator = parseLocator(progress.locator)
        if (locator?.k === 'epub' && typeof locator.f === 'number') {
          fractionRef.current = locator.f
          cfiRef.current = locator.c ?? null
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
        const fraction = Math.min(1, Math.max(0, fractionRef.current))
        const percent = Math.round(((index + fraction) / total) * 1000) / 10
        void saveReadingProgress(materialId, {
          offset: index,
          percent,
          chapter_title: sectionLabel || null,
          quote: quoteRef.current || null,
          mode: 'epub',
          locator: JSON.stringify({
            v: 1,
            k: 'epub',
            s: index,
            f: Math.round(fraction * 1000) / 1000,
            ...(cfiRef.current ? { c: cfiRef.current } : {}),
          }),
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

  /** 把父级请求的跳转应用到一个刚渲染好的 document。 */
  const applyJump = useCallback(
    (doc: Document, jump: EpubJumpTarget | null | undefined): boolean => {
      if (!jump) return false
      const fraction = Math.min(1, Math.max(0, jump.fraction ?? 0))
      const target = doc.scrollingElement ?? doc.documentElement
      if (!target) return false
      // 章节比视口短时不滚，避免「点了书签没反应」的困惑
      const max = Math.max(0, target.scrollHeight - target.clientHeight)
      const top = Math.round(max * fraction)
      if (max > 0 && top > 0) target.scrollTop = top
      fractionRef.current = fraction
      cfiRef.current = jump.cfi ?? null
      return true
    },
    [],
  )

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

        // 高亮：只画本章的
        const visible = (marks ?? []).filter((m) => m.spine == null || m.spine === index)
        if (visible.length > 0) {
          if (!supportsHighlights(target)) {
            if (!warnedScheme.current) {
              warnedScheme.current = true
              onNotice?.(tr('当前浏览器不支持文字高亮，批注仍可在右侧列表查看'))
            }
          } else {
            paintHighlights(target, visible)
          }
        }

        // 续读：首屏或书签跳转落到章节内位置
        const jump = jumpTarget && jumpTarget.spine === index ? jumpTarget : null
        const applied = applyJump(target, jump)
        if (!applied && initialFraction > 0 && index === initialSectionIndex) {
          applyJump(target, { spine: index, fraction: initialFraction, cfi: cfiRef.current })
        }
        if (applied) onJumped?.()

        // 位置跟踪：滚动比例 + 选区
        const scroller = target.scrollingElement ?? target.documentElement
        const syncLocation = () => {
          const max = Math.max(0, scroller.scrollHeight - scroller.clientHeight)
          fractionRef.current = max > 0 ? Math.min(1, scroller.scrollTop / max) : 0
          if (locationRef) locationRef.current = { spine: index, fraction: fractionRef.current, cfi: cfiRef.current }
        }
        syncLocation()
        if (locationRef) locationRef.current = { spine: index, fraction: fractionRef.current, cfi: cfiRef.current }
        scroller?.addEventListener('scroll', syncLocation, { passive: true })

        const emitSelection = () => {
          const selection = readSelection(target, index)
          if (!selection) return
          cfiRef.current = selection.cfi ?? cfiRef.current
          onSelect?.(selection)
        }
        target.addEventListener('pointerup', () => window.setTimeout(emitSelection, 60))
        target.addEventListener('keyup', emitSelection)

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
  }, [status, sectionIndex, marks, jumpTarget])

  // 跨章节跳转：父级给的 spine 不是当前节就切过去，渲染完成后再由上面的 effect 落到节内位置
  useEffect(() => {
    if (!jumpTarget) return
    if (jumpTarget.spine === sectionIndex) return
    const last = Math.max(total - 1, 0)
    if (jumpTarget.spine < 0 || jumpTarget.spine > last) return
    setSectionIndex(jumpTarget.spine)
  }, [jumpTarget, sectionIndex, total])

  // 父级改 jumpTarget 但章节没变时，直接在当前 document 上滚
  useEffect(() => {
    if (!jumpTarget) return
    if (jumpTarget.spine !== sectionIndex) return
    const doc = frameRef.current?.contentDocument
    if (!doc) return
    if (applyJump(doc, jumpTarget)) onJumped?.()
  }, [jumpTarget, sectionIndex, applyJump, onJumped])

  const go = useCallback(
    (delta: number) => {
      const next = Math.min(Math.max(sectionIndex + delta, 0), Math.max(total - 1, 0))
      if (next === sectionIndex) return
      fractionRef.current = 0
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
    fractionRef.current = 0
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
