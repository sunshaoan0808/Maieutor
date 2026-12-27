import { Children, cloneElement, createContext, isValidElement, memo, useContext, useEffect, useMemo, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link, useInRouterContext } from 'react-router-dom'
import {
  BookmarkCheck,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  GripVertical,
  Image as ImageIcon,
  Info,
  Lightbulb,
  NotebookPen,
  OctagonAlert,
  TriangleAlert,
  ZoomIn,
} from 'lucide-react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import { tr } from '../i18n'
import {
  clearChatBlockDragState,
  requestInsertBlockToNotes,
  useBlockHeaderDrag,
  writeChatBlockDragData,
  type ChatDraggableBlock,
} from '../lib/chatBlockDrag'
import { cx } from './controls'
import { toast } from './toast'
import { classifyVisualBlock, extractCodeLanguage, RichVisualBlock } from './RichVisualBlock'
import { extractMaterialIdFromImageUrl, FigureExplainBlock } from './FigureExplainBlock'
import { ImageLightbox } from './ImageLightbox'
import { normalizeModelMarkdown, normalizeUserMarkdown } from './proseSanitize'
import s from './prose.module.css'

const FIGURE_EXPLAIN_LANGS = new Set(['figure-explain', 'image-breakdown'])

const CODE_LANG_LABELS: Record<string, string> = {
  ts: 'TypeScript',
  tsx: 'TSX',
  js: 'JavaScript',
  jsx: 'JSX',
  py: 'Python',
  python: 'Python',
  sh: 'Shell',
  bash: 'Bash',
  zsh: 'Zsh',
  sql: 'SQL',
  json: 'JSON',
  yaml: 'YAML',
  yml: 'YAML',
  md: 'Markdown',
  markdown: 'Markdown',
  html: 'HTML',
  css: 'CSS',
  scss: 'SCSS',
  go: 'Go',
  rs: 'Rust',
  rust: 'Rust',
  java: 'Java',
  cpp: 'C++',
  c: 'C',
  xml: 'XML',
  diff: 'Diff',
  toml: 'TOML',
  dockerfile: 'Dockerfile',
}

function formatCodeLanguage(lang: string): string {
  const clean = lang.trim().toLowerCase()
  if (!clean) return 'Text'
  return CODE_LANG_LABELS[clean] || clean.toUpperCase()
}

function CodeBlock({
  children,
  streaming,
  resolveImageSrc,
  onOpenMaterial,
  onSaveMindmap,
  saveMindmapLabel,
}: {
  children: ReactNode
  streaming?: boolean
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string, prevSource?: string) => Promise<void>
  saveMindmapLabel?: string
}) {
  const [copied, setCopied] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const copyTimerRef = useRef<number | null>(null)
  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current)
        copyTimerRef.current = null
      }
    }
  }, [])
  const text = extractText(children)
  const lang = extractCodeLanguage(children)
  const isFigureExplain = FIGURE_EXPLAIN_LANGS.has(lang)
  const visual = isFigureExplain ? null : classifyVisualBlock(lang, text)
  const codeBlockDrag = useBlockHeaderDrag(
    !streaming && !isFigureExplain && !visual
      ? {
          kind: 'code',
          markdown: `\`\`\`${lang || ''}\n${text.trimEnd()}\n\`\`\``,
          title: formatCodeLanguage(lang),
        }
      : null,
  )
  if (isFigureExplain) {
    return (
      <div data-no-recall-hotkeys="">
        <FigureExplainBlock
          code={text}
          streaming={streaming}
          resolveImageSrc={resolveImageSrc}
          onOpenMaterial={onOpenMaterial}
        />
      </div>
    )
  }
  if (visual) {
    return (
      <RichVisualBlock
        lang={lang}
        code={text}
        kind={visual.kind}
        autoPreview={visual.autoPreview}
        streaming={streaming}
        resolveImageSrc={resolveImageSrc}
        onOpenMaterial={onOpenMaterial}
        onSaveMindmap={onSaveMindmap ? nextSource => onSaveMindmap(nextSource, text) : undefined}
        saveMindmapLabel={saveMindmapLabel}
      >
        {children}
      </RichVisualBlock>
    )
  }
  const lineCount = text.trimEnd().split('\n').length
  return (
    <div className={s.editorialCode} data-no-recall-hotkeys="" data-mx-drag-card="">
      <header className={s.editorialCodeBar} {...codeBlockDrag}>
        <span className={s.codeLangCluster}>
          <span className={s.codeLangPill}>{formatCodeLanguage(lang)}</span>
          {lineCount >= 4 && <span className={s.codeLineMeta}>{lineCount} 行</span>}
        </span>
        <span className={s.codeActionGroup}>
          <button
            type="button"
            className={s.codeCopy}
            data-copied={copied || undefined}
            onClick={() => {
              const writeText = navigator.clipboard?.writeText
              if (!writeText) {
                toast.error('复制失败，请手动选中代码复制')
                return
              }
              void writeText.call(navigator.clipboard, text).then(() => {
                if (!mountedRef.current) return
                setCopied(true)
                if (copyTimerRef.current !== null) {
                  window.clearTimeout(copyTimerRef.current)
                }
                copyTimerRef.current = window.setTimeout(() => {
                  copyTimerRef.current = null
                  if (mountedRef.current) setCopied(false)
                }, 1400)
              }).catch(() => {
                toast.error('复制失败，请手动选中代码复制')
              })
            }}
          >
            {copied ? <Check size={13} strokeWidth={1.75} aria-hidden /> : <Copy size={13} strokeWidth={1.5} aria-hidden />}
            <span>{copied ? '已复制' : '复制'}</span>
          </button>
          <span
            className={s.dragGripHint}
            aria-hidden="true"
            title={tr('按住标题栏拖到分栏笔记')}
          >
            <GripVertical size={13} strokeWidth={1.6} aria-hidden />
          </span>
          <button
            type="button"
            className={s.codeCopy}
            data-no-recall-hotkeys=""
            title={tr('移入笔记')}
            onClick={() => {
              const fence = `\`\`\`${lang || ''}\n${text.trimEnd()}\n\`\`\``
              requestInsertBlockToNotes({ kind: 'code', markdown: fence })
            }}
          >
            <NotebookPen size={13} strokeWidth={1.55} aria-hidden />
            <span>{tr('移入笔记')}</span>
          </button>
        </span>
      </header>
      <div className={s.editorialCodeScroll} data-collapsed={lineCount > 16 && !expanded && !streaming || undefined}>
        <span className={s.editorialLineNumbers} aria-hidden>{Array.from({ length: lineCount }, (_, i) => i + 1).join('\n')}</span>
        <pre>{children}</pre>
      </div>
      {lineCount > 16 && !streaming && (
        <button
          type="button"
          className={s.editorialCodeMore}
          onClick={() => setExpanded(v => !v)}
          aria-expanded={expanded}
        >
          {expanded ? <ChevronUp size={13} strokeWidth={1.6} aria-hidden /> : <ChevronDown size={13} strokeWidth={1.6} aria-hidden />}
          <span>{expanded ? '收起代码' : `展开全部 ${lineCount} 行`}</span>
        </button>
      )}
    </div>
  )
}

function extractText(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(extractText).join('')
  if (node && typeof node === 'object' && 'props' in node) {
    return extractText((node as { props: { children?: ReactNode } }).props.children)
  }
  return ''
}

/**
 * Safe markdown renderer (raw HTML skipped) with GFM, math and code
 * highlighting. External links open outside the app; bound retests stay in the current window.
 */
interface MdastNode {
  type: string
  value?: string
  children?: MdastNode[]
  data?: Record<string, unknown>
}

type CalloutKind = 'note' | 'tip' | 'important' | 'warning' | 'caution'

const CALLOUT_HEAD_RE = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:[ \t]+([^\r\n]+))?(?:\r?\n|$)/i

const CALLOUT_META: Record<CalloutKind, { label: string; Icon: typeof Info }> = {
  note: { label: '注记', Icon: Info },
  tip: { label: '提示', Icon: Lightbulb },
  important: { label: '重点', Icon: BookmarkCheck },
  warning: { label: '注意', Icon: TriangleAlert },
  caution: { label: '警示', Icon: OctagonAlert },
}

/**
 * Parses GitHub / Obsidian callout blockquotes (`> [!NOTE]`, `[!TIP]`, `[!IMPORTANT]`,
 * `[!WARNING]`, `[!CAUTION]`) into structured semantic callout cards without raw HTML.
 */
function remarkAdmonitions() {
  const walk = (node: MdastNode) => {
    if (!node.children) return
    for (const child of node.children) {
      if (child.type === 'blockquote' && child.children?.length) {
        const first = child.children[0]
        if (first.type === 'paragraph' && first.children?.length) {
          const firstText = first.children[0]
          if (firstText.type === 'text' && typeof firstText.value === 'string') {
            const match = CALLOUT_HEAD_RE.exec(firstText.value)
            if (match) {
              const kind = match[1].toLowerCase() as CalloutKind
              const customTitle = match[2]?.trim() || ''
              const rest = firstText.value.slice(match[0].length)
              if (rest) {
                firstText.value = rest
              } else {
                first.children.shift()
                if (first.children[0]?.type === 'break') first.children.shift()
                if (first.children.length === 0) child.children.shift()
              }
              child.data = {
                ...(child.data ?? {}),
                hProperties: {
                  ...((child.data?.hProperties as Record<string, unknown> | undefined) ?? {}),
                  'data-callout': kind,
                  ...(customTitle ? { 'data-callout-title': customTitle } : {}),
                },
              }
            }
          }
        }
      }
      walk(child)
    }
  }
  return (tree: MdastNode) => walk(tree)
}

const LEFTOVER_BOLD_RE = /\*\*([^*\r\n]+?)\*\*/g

/**
 * CommonMark rejects closing `**` when preceded by CJK/ASCII punctuation (e.g. `）`)
 * and immediately followed by a CJK character (e.g. `**马尔可夫决策过程（MDP）**用状态`).
 * Convert any leftover `**...**` spans inside plain text AST nodes into real `strong` nodes.
 */
function remarkCjkStrong() {
  const walk = (node: MdastNode) => {
    if (!node.children || node.type === 'code' || node.type === 'inlineCode' || node.type === 'math' || node.type === 'inlineMath') {
      return
    }
    const nextChildren: MdastNode[] = []
    for (const child of node.children) {
      if (child.type === 'text' && child.value && child.value.includes('**')) {
        const text = child.value
        let last = 0
        let matched = false
        LEFTOVER_BOLD_RE.lastIndex = 0
        let m: RegExpExecArray | null
        while ((m = LEFTOVER_BOLD_RE.exec(text)) !== null) {
          const inner = m[1]
          if (!inner.trim()) continue
          matched = true
          if (m.index > last) {
            nextChildren.push({ type: 'text', value: text.slice(last, m.index) })
          }
          nextChildren.push({ type: 'strong', children: [{ type: 'text', value: inner }] })
          last = m.index + m[0].length
        }
        if (matched) {
          if (last < text.length) {
            nextChildren.push({ type: 'text', value: text.slice(last) })
          }
          continue
        }
      }
      walk(child)
      nextChildren.push(child)
    }
    node.children = nextChildren
  }
  return (tree: MdastNode) => walk(tree)
}

const WIKI_IMAGE_RE = /!\[\[([^\]|\r\n]+?\.(?:png|jpe?g|gif|webp|svg))(?:\|([^\]\r\n]*))?\]\]/gi

function normalizeWikiImages(markdown: string): string {
  if (!markdown.includes('![[')) return markdown
  const lines = markdown.split('\n')
  let inFence = false
  return lines
    .map(line => {
      if (/^\s*```/.test(line)) {
        inFence = !inFence
        return line
      }
      if (inFence) return line
      return line.replace(WIKI_IMAGE_RE, (_full, target: string, alt?: string) => {
        const cleanTarget = target.trim()
        const cleanAlt = (alt ?? '').trim() || cleanTarget.split(/[\\/]/).pop() || ''
        return `![${cleanAlt}](<${cleanTarget}>)`
      })
    })
    .join('\n')
}

const IMAGE_ASSET_HREF_RE = /\.(?:svg|png|jpe?g|gif|webp)(?:[?#].*)?$/i
const EXTERNAL_OR_SPECIAL_HREF_RE = /^(?:https?:|mailto:|tel:|#|data:|blob:)/i

function ProseLink({
  href,
  children,
  resolveImageSrc,
  onOpenMaterial,
}: {
  href?: string
  children?: ReactNode
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
}) {
  const [lightboxOpen, setLightboxOpen] = useState(false)
  const [hoverPos, setHoverPos] = useState<{ left: number; top: number; placement: 'top' | 'bottom' } | null>(null)
  const linkRef = useRef<HTMLAnchorElement | null>(null)
  const hideTimerRef = useRef<number | null>(null)
  useEffect(() => () => {
    if (hideTimerRef.current !== null) window.clearTimeout(hideTimerRef.current)
  }, [])
  const rawHref = (href ?? '').trim()
  const isImageExt = Boolean(rawHref && IMAGE_ASSET_HREF_RE.test(rawHref))
  const isRelativeAsset = Boolean(
    rawHref && isImageExt && !EXTERNAL_OR_SPECIAL_HREF_RE.test(rawHref) && !rawHref.startsWith('/api/'),
  )
  const resolvedHref = isRelativeAsset && resolveImageSrc ? resolveImageSrc(rawHref) : rawHref
  const isLocalApiImage = Boolean(
    resolvedHref &&
      (resolvedHref.startsWith('/api/materials/') || resolvedHref.startsWith('/api/uploads/')) &&
      (isImageExt || /\/api\/materials\/\d+\/file(?:[?#].*)?$/i.test(resolvedHref)),
  )

  if (!isLocalApiImage) {
    return (
      <a href={resolvedHref || href} target="_blank" rel="noreferrer noopener">
        {children}
      </a>
    )
  }

  const label = extractText(children).trim() || '原图预览'
  const materialId = extractMaterialIdFromImageUrl(resolvedHref)

  const showHoverPreview = () => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current)
      hideTimerRef.current = null
    }
    const el = linkRef.current
    if (!el || typeof window === 'undefined') return
    const rect = el.getBoundingClientRect()
    const cardWidth = 320
    const cardHeight = 230
    const margin = 12
    const left = Math.max(
      margin + cardWidth / 2,
      Math.min(window.innerWidth - margin - cardWidth / 2, rect.left + rect.width / 2),
    )
    const canPlaceAbove = rect.top >= cardHeight + margin + 8
    const placement: 'top' | 'bottom' = canPlaceAbove ? 'top' : 'bottom'
    const top = canPlaceAbove ? rect.top - 8 : rect.bottom + 8
    setHoverPos({ left, top, placement })
  }

  const scheduleHidePreview = () => {
    if (hideTimerRef.current !== null) window.clearTimeout(hideTimerRef.current)
    hideTimerRef.current = window.setTimeout(() => {
      hideTimerRef.current = null
      setHoverPos(null)
    }, 120)
  }

  return (
    <>
      <a
        ref={linkRef}
        href={resolvedHref}
        className={s.figureRefLink}
        target="_blank"
        rel="noreferrer noopener"
        onMouseEnter={showHoverPreview}
        onMouseLeave={scheduleHidePreview}
        onFocus={showHoverPreview}
        onBlur={scheduleHidePreview}
        onClick={event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
            return
          }
          event.preventDefault()
          setHoverPos(null)
          setLightboxOpen(true)
        }}
      >
        <ImageIcon size={12} className={s.figureRefIcon} aria-hidden />
        <span>{children}</span>
      </a>
      {hoverPos && typeof document !== 'undefined' && createPortal(
        <div
          className={s.figureHoverCard}
          data-placement={hoverPos.placement}
          style={{ left: hoverPos.left, top: hoverPos.top }}
          role="button"
          tabIndex={0}
          aria-label={`查看大图：${label}`}
          onMouseEnter={showHoverPreview}
          onMouseLeave={scheduleHidePreview}
          onClick={() => {
            setHoverPos(null)
            setLightboxOpen(true)
          }}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              setHoverPos(null)
              setLightboxOpen(true)
            }
          }}
        >
          <img src={resolvedHref} alt={label} className={s.figureHoverImg} />
          <div className={s.figureHoverFoot}>
            <span className={s.figureHoverLabel}>{label}</span>
            <span className={s.figureHoverHint}>点击查看大图</span>
          </div>
        </div>,
        document.body,
      )}
      <ImageLightbox
        open={lightboxOpen}
        src={resolvedHref}
        alt={label}
        caption={label}
        materialId={materialId}
        onOpenMaterial={onOpenMaterial}
        onClose={() => setLightboxOpen(false)}
      />
    </>
  )
}

function isMeaningfulCaption(alt?: string): boolean {
  const clean = (alt ?? '').trim()
  if (!clean || clean.length > 140) return false
  if (/^(?:image|img|screenshot|pasted image|微信图片|图片)[\s_-]*\d*(?:\.[a-z0-9]+)?$/i.test(clean)) return false
  if (/\.(?:png|jpe?g|gif|webp|svg)$/i.test(clean) && !clean.includes(' ')) return false
  return true
}

function ProseImage({
  src,
  alt,
  resolveImageSrc,
  onOpenMaterial,
}: {
  src?: string
  alt?: string
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
}) {
  const resolved = src ? (resolveImageSrc ? resolveImageSrc(src) : src) : ''
  const [failed, setFailed] = useState(false)
  const [lightboxOpen, setLightboxOpen] = useState(false)
  useEffect(() => {
    setFailed(false)
    setLightboxOpen(false)
  }, [resolved])
  if (!resolved || failed) {
    return (
      <span className={s.imgFallback}>
        {alt || '图片未随文档一并上传'}
      </span>
    )
  }
  const materialId = extractMaterialIdFromImageUrl(resolved)
  const showCaption = isMeaningfulCaption(alt)
  const imageBlock: ChatDraggableBlock = {
    kind: 'image',
    markdown: `![${(alt || '图片').replace(/[\[\]]/g, '')}](${resolved})`,
    title: showCaption ? alt : undefined,
  }
  return (
    <span className={s.imgWrap}>
      <span
        className={s.imgFrame}
        draggable
        onDragStart={e => writeChatBlockDragData(e.dataTransfer, imageBlock)}
        onDragEnd={clearChatBlockDragState}
      >
        <img
          src={resolved}
          alt={alt ?? ''}
          loading="lazy"
          className={s.imgInteractive}
          title="点击放大查看原图，也可拖拽到笔记"
          role="button"
          tabIndex={0}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              setLightboxOpen(true)
            }
          }}
          onClick={() => setLightboxOpen(true)}
          onError={() => setFailed(true)}
        />
        <span className={s.imgHoverBar} data-no-recall-hotkeys="">
          <button
            type="button"
            className={s.imgNoteBtn}
            title={tr('移入笔记')}
            aria-label={tr('将图片移入笔记')}
            onClick={e => {
              e.stopPropagation()
              requestInsertBlockToNotes(imageBlock)
            }}
          >
            <NotebookPen size={12} strokeWidth={1.65} aria-hidden />
            <span>{tr('移入笔记')}</span>
          </button>
          <span className={s.imgZoomBadge} aria-hidden>
            <ZoomIn size={13} strokeWidth={1.6} />
          </span>
        </span>
      </span>
      {showCaption && <span className={s.imgCaption}>{alt}</span>}
      <ImageLightbox
        open={lightboxOpen}
        src={resolved}
        alt={alt}
        caption={showCaption ? alt : undefined}
        materialId={materialId}
        onOpenMaterial={onOpenMaterial}
        onClose={() => setLightboxOpen(false)}
      />
    </span>
  )
}

const REMARK_PLUGINS = [remarkGfm, remarkMath, remarkAdmonitions, remarkCjkStrong]
const REHYPE_PLUGINS_FULL: NonNullable<Parameters<typeof ReactMarkdown>[0]['rehypePlugins']> = [
  [rehypeHighlight, { plainText: ['mermaid', 'mindmap', 'mmd', 'figure-explain', 'image-breakdown'] }],
  rehypeKatex,
]
const REHYPE_PLUGINS_STREAMING = [rehypeKatex]

interface ProseContextValue {
  source?: string
  streaming?: boolean
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string, prevSource?: string) => Promise<void>
  saveMindmapLabel?: string
}

interface HastNodeWithPosition {
  position?: {
    start?: { offset?: number }
    end?: { offset?: number }
  }
}

function sliceMarkdownFromNode(source: string | undefined, node: HastNodeWithPosition | undefined): string {
  if (!source || !node?.position) return ''
  const start = node.position.start?.offset
  const end = node.position.end?.offset
  if (typeof start !== 'number' || typeof end !== 'number' || end <= start) return ''
  return source.slice(start, end).trim()
}

function BlockNoteActions({ block }: { block: ChatDraggableBlock }) {
  return (
    <span className={s.blockFloatTools} data-no-recall-hotkeys="">
      <span className={s.dragGripHint} aria-hidden="true" title={tr('按住标题栏拖到分栏笔记')}>
        <GripVertical size={13} strokeWidth={1.6} aria-hidden />
      </span>
      <button
        type="button"
        className={s.blockNoteBtn}
        title={tr('移入笔记')}
        onClick={() => requestInsertBlockToNotes(block)}
      >
        <NotebookPen size={12} strokeWidth={1.6} aria-hidden />
        <span>{tr('移入笔记')}</span>
      </button>
    </span>
  )
}

const ProseContext = createContext<ProseContextValue>({})

function ProseLinkSlot({ href, children }: { href?: string; children?: ReactNode }) {
  const { resolveImageSrc, onOpenMaterial } = useContext(ProseContext)
  const inRouter = useInRouterContext()
  if (inRouter && href && /^\/(?:practice\/\d+\?evaluation=\d+|roadmap\?goal_id=\d+)&retest_id=\d+$/.test(href)) {
    return <Link to={href}>{children}</Link>
  }
  return (
    <ProseLink
      href={href}
      resolveImageSrc={resolveImageSrc}
      onOpenMaterial={onOpenMaterial}
    >
      {children}
    </ProseLink>
  )
}

function ProseImageSlot({ src, alt }: { src?: string; alt?: string }) {
  const { resolveImageSrc, onOpenMaterial } = useContext(ProseContext)
  return (
    <ProseImage
      src={src}
      alt={alt}
      resolveImageSrc={resolveImageSrc}
      onOpenMaterial={onOpenMaterial}
    />
  )
}

function ProsePreSlot({ children }: { children?: ReactNode }) {
  const { streaming, resolveImageSrc, onOpenMaterial, onSaveMindmap, saveMindmapLabel } = useContext(ProseContext)
  return (
    <CodeBlock
      streaming={streaming}
      resolveImageSrc={resolveImageSrc}
      onOpenMaterial={onOpenMaterial}
      onSaveMindmap={onSaveMindmap}
      saveMindmapLabel={saveMindmapLabel}
    >
      {children}
    </CodeBlock>
  )
}

function ProseBlockquoteSlot({
  node,
  children,
  ...rest
}: {
  node?: HastNodeWithPosition
  children?: ReactNode
  'data-callout'?: string
  'data-callout-title'?: string
}) {
  const { source, streaming } = useContext(ProseContext)
  const rawKind = rest['data-callout']
  const rawMarkdown = useMemo(() => sliceMarkdownFromNode(source, node), [source, node])
  const calloutBlock = useMemo<ChatDraggableBlock | null>(() => {
    if (streaming || !rawKind || !(rawKind in CALLOUT_META)) return null
    const kind = rawKind as CalloutKind
    const { label } = CALLOUT_META[kind]
    const title = rest['data-callout-title'] || label
    const fallbackMd = `> [!${kind.toUpperCase()}] ${title}\n> ${extractText(children).trim().replace(/\n/g, '\n> ')}`
    return { kind: 'callout', markdown: rawMarkdown || fallbackMd, title }
  }, [streaming, rawKind, rest, children, rawMarkdown])
  const calloutDrag = useBlockHeaderDrag(calloutBlock)

  if (rawKind && rawKind in CALLOUT_META) {
    const kind = rawKind as CalloutKind
    const { label, Icon } = CALLOUT_META[kind]
    const title = rest['data-callout-title'] || label
    return (
      <aside className={s.callout} data-callout={kind} data-mx-drag-card="" aria-label={title}>
        <div className={s.calloutHead} {...calloutDrag}>
          <Icon strokeWidth={1.65} aria-hidden />
          <span>{title}</span>
          {calloutBlock && <BlockNoteActions block={calloutBlock} />}
        </div>
        <div className={s.calloutBody}>{children}</div>
      </aside>
    )
  }
  return <blockquote {...rest}>{children}</blockquote>
}

function ProseTableSlot({
  node,
  children,
  ...rest
}: {
  node?: HastNodeWithPosition
  children?: ReactNode
}) {
  const { source, streaming } = useContext(ProseContext)
  const rawMarkdown = useMemo(() => sliceMarkdownFromNode(source, node), [source, node])
  const drag = useBlockHeaderDrag(!streaming && rawMarkdown ? { kind: 'table', markdown: rawMarkdown } : null)
  return (
    <div className={s.tableWrap} data-mx-drag-card="">
      <table {...rest}>
        {Children.map(children, child =>
          isValidElement<HTMLAttributes<HTMLElement>>(child) && child.type === 'thead'
            ? cloneElement(child, drag)
            : child,
        )}
      </table>
    </div>
  )
}

// Stable module-level component map so streaming updates or parent callback churn never
// change component identities and unmount/remount heavy children like MindmapCanvas.
const PROSE_COMPONENTS: Components = {
  a: ProseLinkSlot,
  img: ProseImageSlot,
  pre: ProsePreSlot,
  blockquote: ProseBlockquoteSlot,
  table: ProseTableSlot,
}

/**
 * Split streaming markdown into completed top-level blocks (immutable, cached via
 * React.memo) and the single growing tail block so streaming stays O(1) per frame
 * instead of re-parsing the entire document + KaTeX + code blocks every 16ms.
 */
export function splitStreamingMarkdown(source: string): { stable: string[]; active: string } {
  if (!source || source.length < 180) return { stable: [], active: source }
  const lines = source.split('\n')
  const stable: string[] = []
  let blockStart = 0
  let fenceChar: '`' | '~' | null = null
  let fenceLen = 0
  let inMathBlock = false

  const looksLikeBlockContinuation = (line: string): boolean => {
    const t = line.trimStart()
    if (!t) return false
    // Indented continuation, table row, blockquote continuation, footnote/reference def
    if (/^(?: {2,}|\t)/.test(line)) return true
    if (t.startsWith('|') || t.startsWith('>')) return true
    return false
  }

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!inMathBlock) {
      const fenceMatch = /^ {0,3}(`{3,}|~{3,})/.exec(line)
      if (fenceMatch) {
        const ch = fenceMatch[1][0] as '`' | '~'
        const len = fenceMatch[1].length
        if (fenceChar === null) {
          fenceChar = ch
          fenceLen = len
          continue
        }
        if (ch === fenceChar && len >= fenceLen && trimmed === fenceMatch[1]) {
          fenceChar = null
          fenceLen = 0
          continue
        }
      }
    }

    if (fenceChar !== null) continue

    if (/^ {0,3}\$\$/.test(line)) {
      const count = (line.match(/\$\$/g) ?? []).length
      if (count % 2 === 1) {
        inMathBlock = !inMathBlock
      }
      continue
    }

    if (inMathBlock) continue

    // Top-level blank line with non-empty text before and after -> safe block boundary.
    if (trimmed === '' && i > blockStart && i < lines.length - 1) {
      let nextIdx = i + 1
      while (nextIdx < lines.length && lines[nextIdx].trim() === '') nextIdx += 1
      if (nextIdx >= lines.length) break
      if (looksLikeBlockContinuation(lines[nextIdx])) continue
      const chunk = lines.slice(blockStart, i).join('\n')
      if (chunk.trim()) stable.push(chunk)
      blockStart = nextIdx
      i = nextIdx - 1
    }
  }

  const active = lines.slice(blockStart).join('\n')
  return { stable, active }
}

const MemoMarkdownChunk = memo(function MemoMarkdownChunk({
  content,
  streaming,
  resolveImageSrc,
  onOpenMaterial,
  onSaveMindmap,
  saveMindmapLabel,
}: {
  content: string
  streaming?: boolean
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string, prevSource?: string) => Promise<void>
  saveMindmapLabel?: string
}) {
  const ctx = useMemo(
    () => ({ source: content, streaming, resolveImageSrc, onOpenMaterial, onSaveMindmap, saveMindmapLabel }),
    [content, onOpenMaterial, onSaveMindmap, resolveImageSrc, saveMindmapLabel, streaming],
  )
  return (
    <ProseContext.Provider value={ctx}>
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={streaming ? REHYPE_PLUGINS_STREAMING : REHYPE_PLUGINS_FULL}
        skipHtml
        components={PROSE_COMPONENTS}
      >
        {content}
      </ReactMarkdown>
    </ProseContext.Provider>
  )
})

export const Prose = memo(function Prose({
  children,
  streaming,
  variant = 'compact',
  className,
  resolveImageSrc,
  onOpenMaterial,
  onSaveMindmap,
  saveMindmapLabel,
  preserveUserMarkdown = false,
}: {
  children: string
  streaming?: boolean
  variant?: 'compact' | 'document'
  className?: string
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string, prevSource?: string) => Promise<void>
  saveMindmapLabel?: string
  /** Keep user-authored Markdown verbatim (only normalize LaTeX delimiters, never rewrite prose). */
  preserveUserMarkdown?: boolean
}) {
  const normalized = useMemo(() => {
    const withImages = resolveImageSrc ? normalizeWikiImages(children) : children
    return preserveUserMarkdown ? normalizeUserMarkdown(withImages) : normalizeModelMarkdown(withImages)
  }, [children, preserveUserMarkdown, resolveImageSrc])
  const streamingSplit = useMemo(
    () => (streaming ? splitStreamingMarkdown(normalized) : null),
    [normalized, streaming],
  )
  const proseCtx = useMemo(
    () => ({ source: normalized, streaming, resolveImageSrc, onOpenMaterial, onSaveMindmap, saveMindmapLabel }),
    [normalized, onOpenMaterial, onSaveMindmap, resolveImageSrc, saveMindmapLabel, streaming],
  )
  return (
    <div className={cx(s.prose, className)} data-variant={variant}>
      {streaming && streamingSplit && streamingSplit.stable.length > 0 ? (
        <>
          {streamingSplit.stable.map((block, idx) => (
            <MemoMarkdownChunk
              key={idx}
              content={block}
              streaming={false}
              resolveImageSrc={resolveImageSrc}
              onOpenMaterial={onOpenMaterial}
              onSaveMindmap={onSaveMindmap}
              saveMindmapLabel={saveMindmapLabel}
            />
          ))}
          {streamingSplit.active && (
            <MemoMarkdownChunk
              content={streamingSplit.active}
              streaming
              resolveImageSrc={resolveImageSrc}
              onOpenMaterial={onOpenMaterial}
              onSaveMindmap={onSaveMindmap}
              saveMindmapLabel={saveMindmapLabel}
            />
          )}
        </>
      ) : (
        <ProseContext.Provider value={proseCtx}>
          <ReactMarkdown
            remarkPlugins={REMARK_PLUGINS}
            rehypePlugins={streaming ? REHYPE_PLUGINS_STREAMING : REHYPE_PLUGINS_FULL}
            skipHtml
            components={PROSE_COMPONENTS}
          >
            {normalized}
          </ReactMarkdown>
        </ProseContext.Provider>
      )}
      {streaming && <span className={s.caret} aria-hidden />}
    </div>
  )
})
