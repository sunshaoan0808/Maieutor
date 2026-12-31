import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { CircleAlert, CircleCheck, FolderKanban, Info } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { Button, Checkbox, Dialog, Empty, MasteryPips } from '../../ui'
import { Prose } from '../../ui/Prose'
import { ConceptDotsMini, useSinceLastVisit } from '../../ui/ConceptProgress'
import { useAuthStore } from '../../stores/authStore'
import { materialAssetUrl, type MaterialChapter, type MaterialItem } from '../../services/materialApi'
import type { ChatProject } from '../../services/conversationApi'
import type { ChapterProgressSnapshot } from '../../services/learningApi'
import { headingId, outlineOf, type OutlineEntry } from './materialModel'
import { parsePdfBlocks, pdfBlockMarkdown, pdfBlockNeedsRichText, pdfRunningHeaderBases, runningHeaderBase } from './pdfBlocks'
import { FIGURE_CAPTION_LINE } from './readerUtils'
import s from './materials.module.css'

export function StatusIcon({ tone }: { tone: string }) {
  if (tone === 'success') return <CircleCheck aria-hidden />
  if (tone === 'danger' || tone === 'warning') return <CircleAlert aria-hidden />
  return <Info aria-hidden />
}

/* PDF figures have no intrinsic dimensions in the extracted markdown, so
   native lazy-loading considers every zero-height image "near the viewport"
   and downloads the whole document at once. Gate src behind an observer and
   keep a sized placeholder so only figures the reader approaches are fetched. */
export function PdfFigure({ materialId, src }: { materialId: number; src: string }) {
  const ref = useRef<HTMLElement | null>(null)
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') {
      setShown(true)
      return
    }
    const node = ref.current
    if (!node) return
    const observer = new IntersectionObserver(
      entries => {
        if (entries.some(entry => entry.isIntersecting)) {
          setShown(true)
          observer.disconnect()
        }
      },
      { rootMargin: '240px 0px' },
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return (
    <figure ref={ref} className={s.pdfFigure}>
      {shown
        ? <img src={materialAssetUrl(materialId, src)} alt="" loading="lazy" decoding="async" />
        : <span className={s.pdfFigurePlaceholder} aria-hidden="true" />}
    </figure>
  )
}

/* ============================================================================
   Text — markdown gets headings with ids for the outline; everything else
   reads as plain serif text.
   ========================================================================== */
export function MaterialText({
  materialId,
  content,
  markdown,
  outlineCount,
  pdf = false,
  pdfHeadingIds,
  onOpenPdfPage,
}: {
  materialId: number
  content: string
  markdown: boolean
  outlineCount: number
  pdf?: boolean
  pdfHeadingIds?: string[]
  onOpenPdfPage?: (pageNo: number) => void
}) {
  const ref = useRef<HTMLDivElement | null>(null)

  // Give rendered headings the same ids the outline computes.
  useEffect(() => {
    if (!markdown || outlineCount < 2 || !ref.current) return
    // PDF block headings already carry ids from outlineOf; only Markdown needs mapping.
    if (pdf) return
    const hs = ref.current.querySelectorAll<HTMLElement>('h1, h2, h3, h4')
    hs.forEach((h, i) => {
      if (h.id) return
      h.id = headingId(h.textContent ?? '', i)
    })
  }, [content, markdown, outlineCount, pdf])

  const pdfBlocks = useMemo(() => {
    if (!pdf || !markdown) return []
    const blocks = parsePdfBlocks(content)
    const headers = pdfRunningHeaderBases(blocks)
    return headers.size === 0
      ? blocks
      : blocks.filter(block => {
          if (block.kind !== 'heading') return true
          const base = runningHeaderBase(block.text)
          return !base || !headers.has(base)
        })
  }, [pdf, markdown, content])

  if (!markdown) return <p className={s.plain} data-material-prose-body="true">{content}</p>
  if (pdf) {
    let headingSeq = 0
    return (
      <div ref={ref} className={s.text} data-material-prose-body="true" data-pdf-blocks="true">
        {pdfBlocks.map((block, index) => {
          if (block.kind === 'page') {
            const pageNo = block.pageNo
            if (pageNo && onOpenPdfPage) {
              return (
                <button
                  key={index}
                  type="button"
                  className={s.pdfPageMark}
                  aria-label={`看第 ${pageNo} 页原页`}
                  onClick={() => onOpenPdfPage(pageNo)}
                >
                  第 {pageNo} 页 · 看原页
                </button>
              )
            }
            return <div key={index} className={s.pdfPageMark} aria-hidden="true">第 {block.pageNo ?? '?'} 页</div>
          }
          if (block.kind === 'heading') {
            const level = Math.min(2, Math.max(0, block.level))
            const Tag = (level === 0 ? 'h3' : level === 1 ? 'h4' : 'h5') as 'h3' | 'h4' | 'h5'
            // 题注不是目录条目，别占 id 序号，否则目录跳转会错位。
            const inOutline = !FIGURE_CAPTION_LINE.test(block.text)
            const id = inOutline ? pdfHeadingIds?.[headingSeq] ?? headingId(block.text, headingSeq) : undefined
            if (inOutline) headingSeq += 1
            return (
              <Tag key={index} id={id} className={s.pdfHeading} data-level={level}>
                {block.text}
              </Tag>
            )
          }
          if (block.kind === 'figure') {
            const src = /^!\[[^\]]*\]\(([^)\s]+)/.exec(block.text)?.[1]
            if (!src) return null
            return <PdfFigure key={index} materialId={materialId} src={src} />
          }
          if (pdfBlockNeedsRichText(block.text)) {
            return (
              <Prose key={index} className={s.pdfRich} resolveImageSrc={src => materialAssetUrl(materialId, src)}>
                {pdfBlockMarkdown(block.text)}
              </Prose>
            )
          }
          return <p key={index} className={s.pdfPara}>{block.text}</p>
        })}
      </div>
    )
  }
  return (
    <div ref={ref} className={s.text} data-material-prose-body="true">
      <Prose resolveImageSrc={src => materialAssetUrl(materialId, src)}>{content}</Prose>
    </div>
  )
}

/* ============================================================================
   Outline — follows the reader with scroll-spy
   ========================================================================== */
export function Outline({
  items,
  scrollRoot,
  chapters,
  onJump,
  onReadingChapterChange,
}: {
  items: ReturnType<typeof outlineOf>
  scrollRoot: React.RefObject<HTMLDivElement | null>
  chapters?: MaterialChapter[]
  onJump: (entry: OutlineEntry) => void
  onReadingChapterChange?: (id: number | null) => void
}) {
  const [active, setActive] = useState(0)
  const minLevel = Math.min(...items.map(i => i.level))
  const headingToOutlineIndex = useMemo(() => {
    const map = new Map<number, number>()
    items.forEach((item, idx) => {
      if (item.headingIndex !== null) map.set(item.headingIndex, idx)
    })
    return map
  }, [items])

  useEffect(() => {
    const title = items[active]?.text.trim()
    const matches = (chapters ?? []).filter(ch => ch.title.trim() === title)
    onReadingChapterChange?.(matches.length === 1 ? matches[0].id : null)
  }, [active, chapters, items, onReadingChapterChange])

  useEffect(() => {
    const root = scrollRoot.current
    if (!root) return
    const onScroll = () => {
      const hs = root.querySelectorAll<HTMLElement>('h1[id], h2[id], h3[id], h4[id]')
      let currentHeading = -1
      const top = root.getBoundingClientRect().top + 80
      hs.forEach((h, i) => {
        if (h.getBoundingClientRect().top <= top) currentHeading = i
      })
      if (currentHeading >= 0) {
        const mapped = headingToOutlineIndex.get(currentHeading)
        if (mapped !== undefined) setActive(mapped)
      } else {
        setActive(0)
      }
    }
    root.addEventListener('scroll', onScroll, { passive: true })
    onScroll()
    return () => root.removeEventListener('scroll', onScroll)
  }, [scrollRoot, items, headingToOutlineIndex])

  const jump = (i: number) => {
    const entry = items[i]
    if (!entry) return
    setActive(i)
    onJump(entry)
  }

  const withMastery = chapters ?? []
  const userId = useAuthStore(state => state.user?.id ?? null)
  const snapshots = useMemo(() => withMastery
    .filter(c => c.mastery_projection?.concepts)
    .map(c => ({ chapter_id: c.id, concepts: c.mastery_projection!.concepts })), [withMastery])
  const glow = useSinceLastVisit(userId == null ? null : String(userId), snapshots)

  return (
    <nav className={s.outline} aria-label="目录">
      <p className={s.outlineTitle}>目录</p>
      <ol className={s.outlineList}>
        {items.map((it, i) => (
          <li key={`${it.line}-${i}`}>
            <button
              type="button"
              className={s.outlineItem}
              data-active={i === active || undefined}
              style={{ '--indent': it.level - minLevel } as CSSProperties}
              onClick={() => jump(i)}
            >
              {it.text}
            </button>
          </li>
        ))}
      </ol>
      {withMastery.length > 0 && (
        <>
          <p className={s.outlineTitle} style={{ marginTop: '1.5rem' }}>
            知识点进展
          </p>
          <ul className={s.chapters}>
            {withMastery.map(c => {
              const projection = c.mastery_projection
              const concepts = projection?.concepts
              const fresh = glow.get(c.id)
              return <li key={c.id} className={s.chapter} data-has-dots={String(!!concepts?.length)}>
                <span title={c.title}>{c.title}{fresh && <span className={s.chapterFresh}>{trf('新进展 {0}', [fresh.size])}</span>}</span>
                {concepts?.length
                  ? <ConceptDotsMini after={projection as ChapterProgressSnapshot} glowIds={fresh} className={s.chapterDots} />
                  : <span>{c.mastery_level != null
                    ? <MasteryPips level={Math.round((c.mastery_level / 100) * 5)} />
                    : projection?.reason === 'no_concepts' ? tr('未拆出知识点') : tr('待验证')}</span>}
              </li>
            })}
          </ul>
        </>
      )}
    </nav>
  )
}

/* ============================================================================
   Projects — which chat projects should always consult this material
   ========================================================================== */
export function ProjectsDialog({
  open,
  onOpenChange,
  material,
  projects,
  onSave,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  material: MaterialItem
  projects: ChatProject[]
  onSave: (ids: number[]) => Promise<void>
}) {
  const [picked, setPicked] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (open) setPicked(material.project_ids ?? [])
  }, [open, material.project_ids])

  const visible = projects.filter(p => !p.is_archived || picked.includes(p.id))
  let body: ReactNode
  if (visible.length === 0) {
    body = <Empty align="start" icon={<FolderKanban />} title="还没有项目" body="在教练对话里新建项目后，就能把资料归进去。" />
  } else {
    body = (
      <ul className={s.projectList}>
        {visible.map(p => (
          <li key={p.id} className={s.projectRow}>
            <span className={s.projectDot} style={{ '--dot': p.color } as CSSProperties} aria-hidden />
            <Checkbox
              label={p.name}
              checked={picked.includes(p.id)}
              onCheckedChange={v => setPicked(prev => (v ? [...prev, p.id] : prev.filter(x => x !== p.id)))}
            />
            <span className={s.projectMeta}>{p.conversation_count} 个对话</span>
          </li>
        ))}
      </ul>
    )
  }
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="归入项目"
      description="项目里的对话会自动参考其中的资料。"
      width={28}
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={visible.length === 0}
            onClick={async () => {
              setBusy(true)
              try {
                await onSave(picked)
              } finally {
                setBusy(false)
              }
            }}
          >
            保存
          </Button>
        </>
      }
    >
      {body}
    </Dialog>
  )
}
