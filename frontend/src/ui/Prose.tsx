import { memo, useEffect, useRef, useState, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import { cx } from './controls'
import { toast } from './toast'
import { classifyVisualBlock, extractCodeLanguage, RichVisualBlock } from './RichVisualBlock'
import { normalizeModelMarkdown } from './proseSanitize'
import s from './prose.module.css'

function CodeBlock({ children, streaming }: { children: ReactNode; streaming?: boolean }) {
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
  const visual = classifyVisualBlock(lang, text)
  if (visual) {
    return (
      <RichVisualBlock
        lang={lang}
        code={text}
        kind={visual.kind}
        autoPreview={visual.autoPreview}
        streaming={streaming}
      >
        {children}
      </RichVisualBlock>
    )
  }
  const lineCount = text.trimEnd().split('\n').length
  return (
    <div className={s.editorialCode} data-no-recall-hotkeys="">
      <header className={s.editorialCodeBar}><span>{lang || 'code'}</span>
      <button
        type="button"
        className={s.codeCopy}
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
        {copied ? '已复制' : '复制'}
      </button>
      </header>
      <div className={s.editorialCodeScroll} data-collapsed={lineCount > 16 && !expanded && !streaming || undefined}>
        <span className={s.editorialLineNumbers} aria-hidden>{Array.from({ length: lineCount }, (_, i) => i + 1).join('\n')}</span>
        <pre>{children}</pre>
      </div>
      {lineCount > 16 && !streaming && <button type="button" className={s.editorialCodeMore} onClick={() => setExpanded(v => !v)} aria-expanded={expanded}>{expanded ? '收起代码' : `展开全部 ${lineCount} 行`}</button>}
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
 * highlighting. Links always open outside the app.
 */
interface MdastNode {
  type: string
  value?: string
  children?: MdastNode[]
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

function ProseImage({
  src,
  alt,
  resolveImageSrc,
}: {
  src?: string
  alt?: string
  resolveImageSrc?: (src: string) => string
}) {
  const [failed, setFailed] = useState(false)
  const resolved = src ? (resolveImageSrc ? resolveImageSrc(src) : src) : ''
  if (!resolved || failed) {
    return (
      <span className={s.imgFallback}>
        {alt || '图片未随文档一并上传'}
      </span>
    )
  }
  return <img src={resolved} alt={alt ?? ''} loading="lazy" onError={() => setFailed(true)} />
}

export const Prose = memo(function Prose({
  children,
  streaming,
  className,
  resolveImageSrc,
}: {
  children: string
  streaming?: boolean
  className?: string
  resolveImageSrc?: (src: string) => string
}) {
  const normalized = normalizeModelMarkdown(children)
  return (
    <div className={cx(s.prose, className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath, remarkCjkStrong]}
        rehypePlugins={[rehypeHighlight, rehypeKatex]}
        skipHtml
        components={{
          a: props => <a {...props} target="_blank" rel="noreferrer noopener" />,
          img: props => <ProseImage src={props.src} alt={props.alt} resolveImageSrc={resolveImageSrc} />,
          pre: props => <CodeBlock streaming={streaming}>{props.children}</CodeBlock>,
          table: ({ children, ...rest }) => (
            <div className={s.tableWrap}>
              <table {...rest}>{children}</table>
            </div>
          ),
        }}
      >
        {normalized}
      </ReactMarkdown>
      {streaming && <span className={s.caret} aria-hidden />}
    </div>
  )
})
