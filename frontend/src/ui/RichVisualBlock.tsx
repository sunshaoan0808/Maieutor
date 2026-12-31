import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { Check, Code2, Copy, Download, Eye, Loader2, Maximize2, Minimize2, NotebookPen, Pencil, RotateCcw, Save } from 'lucide-react'
import DOMPurify from 'dompurify'
import { tr } from '../i18n'
import { requestInsertBlockToNotes, useBlockHeaderDrag, type ChatDraggableBlock } from '../lib/chatBlockDrag'
import { MermaidCanvas, MindmapLayoutSwitch, type MermaidCanvasHandle } from './DiagramControls'
import { toast } from './toast'
import {
  MindmapCanvas,
  buildMindmapSvgString,
  isMindmapSource,
  looksLikeAsciiTree,
  normalizeAsciiTreeToMindmap,
  parseMermaidMindmapWithMeta,
  type MindmapCanvasHandle,
  type MindmapLayoutMode,
  type MindmapNode,
  type MindmapRelation,
} from './MindmapCanvas'
import { serializeMindmapToMermaid } from './mindmapTree'
import s from './richVisual.module.css'

export type VisualKind = 'mermaid' | 'html'

const MERMAID_LANGS = new Set(['mermaid', 'mindmap', 'mmd'])
const ALWAYS_PREVIEW_HTML_LANGS = new Set(['visual-html', 'html-preview', 'svg'])
const OPTIONAL_HTML_LANGS = new Set(['html', 'htm'])

export function extractCodeLanguage(node: ReactNode): string {
  if (node && typeof node === 'object' && 'props' in node) {
    const props = (node as { props?: { className?: string; children?: ReactNode } }).props
    const match = /\blanguage-([a-z0-9_-]+)\b/i.exec(props?.className ?? '')
    if (match) return match[1].toLowerCase()
    if (props?.children) return extractCodeLanguage(props.children)
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      const lang = extractCodeLanguage(item)
      if (lang) return lang
    }
  }
  return ''
}

const MERMAID_FALLBACK_LANGS = new Set(['', 'text', 'txt', 'plaintext', 'markdown', 'md'])
const MERMAID_HEADER_RE = /^\s*(?:mindmap|flowchart|graph|sequenceDiagram|stateDiagram(?:-v2)?|classDiagram|erDiagram)\b/i

export function classifyVisualBlock(lang: string, code: string): { kind: VisualKind; autoPreview: boolean } | null {
  const normalized = lang.toLowerCase()
  if (MERMAID_LANGS.has(normalized)) return { kind: 'mermaid', autoPreview: true }
  if (ALWAYS_PREVIEW_HTML_LANGS.has(normalized)) return { kind: 'html', autoPreview: true }
  if (OPTIONAL_HTML_LANGS.has(normalized)) {
    const trimmed = code.trim()
    const looksVisual =
      /^<!doctype\s+html/i.test(trimmed)
      || /<(?:html|svg|canvas|style)\b/i.test(trimmed)
      || (/<div\b[^>]*style=/i.test(trimmed) && trimmed.length >= 80)
    return { kind: 'html', autoPreview: looksVisual }
  }
  if (MERMAID_FALLBACK_LANGS.has(normalized)) {
    const trimmed = code.trim()
    if (MERMAID_HEADER_RE.test(trimmed) || looksLikeAsciiTree(trimmed)) {
      return { kind: 'mermaid', autoPreview: true }
    }
  }
  return null
}

function normalizeMermaidSource(lang: string, code: string): string {
  const trimmed = code.replace(/^\uFEFF/, '').trim()
  if (looksLikeAsciiTree(trimmed) && !/^mindmap\b/i.test(trimmed)) {
    return normalizeAsciiTreeToMindmap(trimmed)
  }
  if (lang === 'mindmap' && !/^mindmap\b/i.test(trimmed)) {
    return `mindmap\n${trimmed}`
  }
  return trimmed
}

function detectMermaidBadge(lang: string, code: string, hasMindmap: boolean): string {
  if (hasMindmap || isMindmapSource(lang, code)) return tr('思维导图')
  const head = code.replace(/^\uFEFF/, '').trimStart()
  if (/^(?:flowchart|graph)\b/i.test(head)) return tr('流程图')
  if (/^sequenceDiagram\b/i.test(head)) return tr('时序图')
  if (/^stateDiagram(?:-v2)?\b/i.test(head)) return tr('状态图')
  if (/^erDiagram\b/i.test(head)) return tr('关系图')
  if (/^classDiagram\b/i.test(head)) return tr('类图')
  return tr('图表渲染')
}

function isDarkMode(): boolean {
  if (typeof document === 'undefined') return false
  return document.documentElement.dataset.mxTheme === 'dark'
    || document.documentElement.dataset.theme === 'dark'
    || document.documentElement.classList.contains('dark')
}

let mermaidLoader: Promise<typeof import('mermaid')> | null = null
function loadMermaid() {
  if (!mermaidLoader) mermaidLoader = import('mermaid')
  return mermaidLoader
}

export function buildSandboxedHtml(code: string, lang: string, frameId: string, dark: boolean): string {
  const trimmed = code.trim()
  const csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:;"
  const baseCss = `
    :root {
      color-scheme: ${dark ? 'dark' : 'light'};
      --mx-bg: ${dark ? '#1A1916' : '#FAF8F4'};
      --mx-card: ${dark ? '#23211D' : '#FFFFFF'};
      --mx-surface: ${dark ? '#2B2823' : '#F4F1EA'};
      --mx-border: ${dark ? 'rgba(255,255,255,0.11)' : 'rgba(28,25,23,0.10)'};
      --mx-border-strong: ${dark ? 'rgba(255,255,255,0.18)' : 'rgba(28,25,23,0.18)'};
      --mx-text: ${dark ? '#F3EFE7' : '#1E1B18'};
      --mx-muted: ${dark ? '#A69F95' : '#6F685F'};
      --mx-accent: ${dark ? '#60A5FA' : '#2563EB'};
      --mx-green: ${dark ? '#34D399' : '#2B8A6E'};
      --mx-amber: ${dark ? '#F59E0B' : '#D99036'};
      --mx-slate: ${dark ? '#94A3B8' : '#8E9AA8'};
      --mx-blue: ${dark ? '#60A5FA' : '#3B82F6'};
      --mx-danger: ${dark ? '#F87171' : '#DC2626'};
      --mx-radius: 14px;
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 16px;
      background: var(--mx-bg);
      color: var(--mx-text);
      font-family: -apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
      font-size: 14px;
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
      overflow-x: auto;
    }
    svg { max-width: 100%; height: auto; display: block; margin: 0 auto; }
    .mx-widget {
      background: var(--mx-card);
      border: 1px solid var(--mx-border);
      border-radius: var(--mx-radius);
      padding: 18px 20px;
      box-shadow: ${dark
        ? 'inset 0 1px 0 rgba(255,255,255,0.06), 0 1px 3px rgba(0,0,0,0.28)'
        : 'inset 0 1px 0 rgba(255,255,255,0.7), 0 1px 3px rgba(28,25,23,0.05)'};
    }
    .mx-title {
      margin: 0 0 4px;
      font-size: 16px;
      font-weight: 650;
      letter-spacing: -0.01em;
      color: var(--mx-text);
    }
    .mx-subtitle {
      margin: 0 0 14px;
      font-size: 12.5px;
      color: var(--mx-muted);
    }
    .mx-fields {
      display: grid;
      grid-template-columns: 1fr;
      gap: 12px;
      margin-bottom: 16px;
    }
    .mx-fields.is-2col {
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    }
    .mx-field {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .mx-label, label {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-size: 12.5px;
      font-weight: 500;
      color: var(--mx-muted);
    }
    .mx-input, input[type="number"], input[type="text"], select {
      width: 100%;
      height: 38px;
      padding: 0 14px;
      border: 1px solid var(--mx-border);
      border-radius: 999px;
      background: ${dark ? 'rgba(255,255,255,0.04)' : '#FFFFFF'};
      color: var(--mx-text);
      font-family: inherit;
      font-size: 14px;
      font-variant-numeric: tabular-nums;
      outline: none;
      box-shadow: inset 0 1px 2px rgba(0,0,0,${dark ? '0.2' : '0.04'});
      transition: border-color 140ms ease, box-shadow 140ms ease;
    }
    .mx-input:focus, input[type="number"]:focus, input[type="text"]:focus, select:focus {
      border-color: var(--mx-green);
      box-shadow: 0 0 0 3px ${dark ? 'rgba(52,211,153,0.18)' : 'rgba(43,138,110,0.14)'};
    }
    .mx-range, input[type="range"] {
      width: 100%;
      accent-color: var(--mx-green);
      cursor: pointer;
    }
    .mx-kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 12px 18px;
      padding-top: 14px;
      border-top: 1px solid var(--mx-border);
    }
    .mx-kpi {
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .mx-kpi-label {
      font-size: 12px;
      color: var(--mx-muted);
    }
    .mx-kpi-val {
      font-size: 20px;
      font-weight: 700;
      letter-spacing: -0.02em;
      font-variant-numeric: tabular-nums;
      color: var(--mx-text);
    }
    .mx-kpi-val.is-green { color: var(--mx-green); }
    .mx-kpi-val.is-amber { color: var(--mx-amber); }
    .mx-kpi-val.is-danger { color: var(--mx-danger); }
    .mx-kpi-val.is-accent { color: var(--mx-accent); }
    .mx-bar {
      display: flex;
      width: 100%;
      height: 14px;
      margin-top: 14px;
      border-radius: 999px;
      overflow: hidden;
      background: var(--mx-surface);
    }
    .mx-bar-seg {
      height: 100%;
      transition: width 180ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .mx-legend {
      display: flex;
      flex-wrap: wrap;
      gap: 8px 14px;
      margin-top: 9px;
      font-size: 12px;
      color: var(--mx-muted);
    }
    .mx-legend-item {
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }
    .mx-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      flex: none;
    }
    .mx-tabs {
      display: inline-flex;
      gap: 4px;
      padding: 3px;
      margin-bottom: 12px;
      border-radius: 10px;
      background: var(--mx-surface);
    }
    .mx-tab, .mx-btn {
      border: 0;
      border-radius: 7px;
      padding: 5px 11px;
      background: transparent;
      color: var(--mx-muted);
      font-family: inherit;
      font-size: 12.5px;
      font-weight: 550;
      cursor: pointer;
      transition: background 140ms ease, color 140ms ease;
    }
    .mx-tab.is-active, .mx-tab[aria-selected="true"] {
      background: var(--mx-card);
      color: var(--mx-text);
      box-shadow: 0 1px 2px rgba(0,0,0,${dark ? '0.28' : '0.08'});
    }
    .mx-btn {
      background: var(--mx-surface);
      color: var(--mx-text);
      border: 1px solid var(--mx-border);
    }
    .mx-btn:hover { border-color: var(--mx-border-strong); }
    .mx-note {
      margin-top: 10px;
      font-size: 12px;
      color: var(--mx-muted);
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      font-variant-numeric: tabular-nums;
    }
    th, td {
      padding: 7px 10px;
      text-align: left;
      border-bottom: 1px solid var(--mx-border);
    }
    th {
      font-size: 12px;
      font-weight: 600;
      color: var(--mx-muted);
    }
  `
  const heightScript = `<script>
    (function(){
      var id = ${JSON.stringify(frameId)};
      function send(){
        try {
          var h = Math.max(
            document.body ? document.body.scrollHeight : 0,
            document.documentElement ? document.documentElement.scrollHeight : 0
          );
          if (h > 0) window.parent.postMessage({ type: 'mx-visual-height', id: id, height: h }, '*');
        } catch(e) {}
      }
      window.addEventListener('load', send);
      window.addEventListener('input', send, true);
      window.addEventListener('change', send, true);
      window.addEventListener('click', function(){ setTimeout(send, 20); }, true);
      if (typeof ResizeObserver !== 'undefined' && document.body) {
        new ResizeObserver(send).observe(document.body);
      }
      setTimeout(send, 60);
      setTimeout(send, 300);
    })();
  </script>`

  const injectHead = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}"><style>${baseCss}</style>`
  const leadingTrivia = /^(?:\s|<!--[\s\S]*?-->)*/

  if (/^(?:\s|<!--[\s\S]*?-->)*<!doctype\s+html/i.test(trimmed) || /^(?:\s|<!--[\s\S]*?-->)*<html[\s>]/i.test(trimmed)) {
    let doc = trimmed
      .replace(/^(?:\s|<!--[\s\S]*?-->)*<!doctype[^>]*>/i, '')
      .replace(leadingTrivia, '')
      .replace(/^<html\b[^>]*>/i, '')
      .replace(/<\/html>(?:\s|<!--[\s\S]*?-->)*$/i, '')
      .replace(leadingTrivia, '')

    const hasOpeningHead = /^<head\b[^>]*>/i.test(doc)
    if (hasOpeningHead) {
      doc = doc.replace(/^<head\b[^>]*>/i, '')
      if (/<\/body>/i.test(doc)) {
        doc = doc.replace(/<\/body>/i, `${heightScript}</body>`)
      } else {
        doc = `${doc}${heightScript}`
      }
      return `<!doctype html><html><head>${injectHead}${doc}</html>`
    }

    if (/^<body\b[^>]*>/i.test(doc)) {
      if (/<\/body>/i.test(doc)) {
        doc = doc.replace(/<\/body>/i, `${heightScript}</body>`)
      } else {
        doc = `${doc}${heightScript}`
      }
      return `<!doctype html><html><head>${injectHead}</head>${doc}</html>`
    }

    return `<!doctype html><html><head>${injectHead}</head><body>${doc}${heightScript}</body></html>`
  }

  const bodyContent = lang === 'svg' && !trimmed.startsWith('<svg')
    ? `<svg xmlns="http://www.w3.org/2000/svg">${trimmed}</svg>`
    : trimmed

  return `<!doctype html><html><head>${injectHead}</head><body>${bodyContent}${heightScript}</body></html>`
}

export function sanitizeSvg(rawSvg: string): string {
  return DOMPurify.sanitize(rawSvg, {
    USE_PROFILES: { svg: true, svgFilters: true, html: true },
    HTML_INTEGRATION_POINTS: { foreignobject: true },
    ADD_TAGS: ['foreignObject'],
    ADD_ATTR: ['xmlns', 'dominant-baseline', 'text-anchor', 'marker-end', 'marker-start', 'viewBox', 'preserveAspectRatio'],
    FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form'],
    FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'onfocus'],
  })
}

export function RichVisualBlock({
  lang,
  code,
  kind,
  autoPreview,
  streaming,
  resolveImageSrc,
  onOpenMaterial,
  onSaveMindmap,
  saveMindmapLabel,
  externalEditing,
  onRequestExternalEdit,
  onRequestSourceEdit,
  embeddedInEditor,
  compactMindmap,
  onDraftCodeChange,
  children,
}: {
  lang: string
  code: string
  kind: VisualKind
  autoPreview: boolean
  streaming?: boolean
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string) => Promise<void>
  saveMindmapLabel?: string
  externalEditing?: boolean
  onRequestExternalEdit?: () => void
  onRequestSourceEdit?: () => void
  embeddedInEditor?: boolean
  compactMindmap?: { title: ReactNode; actions: ReactNode }
  onDraftCodeChange?: (nextCode: string) => void
  children: ReactNode
}) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const [mode, setMode] = useState<'preview' | 'code'>(autoPreview ? 'preview' : 'code')
  const [copied, setCopied] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const canvasRef = useRef<MindmapCanvasHandle | MermaidCanvasHandle | null>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const [svg, setSvg] = useState<string>('')
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(() => new Set())
  const [mindmapMode, setMindmapMode] = useState<MindmapLayoutMode>('balanced')
  const [editingMindmap, setEditingMindmap] = useState(false)
  const [editedCode, setEditedCode] = useState(code)
  const [editPast, setEditPast] = useState<string[]>([])
  const [editFuture, setEditFuture] = useState<string[]>([])
  const [savingChapterMindmap, setSavingChapterMindmap] = useState(false)
  const [savedChapterMindmap, setSavedChapterMindmap] = useState(false)
  const [renderError, setRenderError] = useState<string>('')
  const [frameHeight, setFrameHeight] = useState(320)
  const [dark, setDark] = useState(isDarkMode)
  const copyTimer = useRef<number | null>(null)
  const lastEmittedCodeRef = useRef<string | null>(null)
  useEffect(() => {
    if (lastEmittedCodeRef.current !== null && code === lastEmittedCodeRef.current) {
      lastEmittedCodeRef.current = null
      return
    }
    setEditedCode(code)
    setEditPast([])
    setEditFuture([])
    setSavedChapterMindmap(false)
  }, [code])
  const effectiveCode = editingMindmap || externalEditing || editedCode !== code ? editedCode : code
  const parsedMindmapGraph = useMemo(
    () => (kind === 'mermaid' && !streaming && isMindmapSource(lang, effectiveCode) ? parseMermaidMindmapWithMeta(effectiveCode) : null),
    [kind, lang, effectiveCode, streaming],
  )
  const parsedMindmap = parsedMindmapGraph?.root ?? null
  const parsedMindmapRelations = parsedMindmapGraph?.relations ?? []
  const isVisualCanvasEditable = Boolean(parsedMindmap && (externalEditing || editingMindmap))

  const handleVisualGraphChange = (nextRoot: MindmapNode, nextRelations: MindmapRelation[]) => {
    const nextCode = serializeMindmapToMermaid(nextRoot, nextRelations)
    setEditPast(prev => [...prev.slice(-39), effectiveCode])
    setEditFuture([])
    setEditedCode(nextCode)
    setSavedChapterMindmap(false)
    lastEmittedCodeRef.current = nextCode
    onDraftCodeChange?.(nextCode)
  }

  const handleVisualUndo = () => {
    if (editPast.length === 0) return
    const prevCode = editPast[editPast.length - 1]
    setEditPast(p => p.slice(0, -1))
    setEditFuture(f => [effectiveCode, ...f.slice(0, 39)])
    setEditedCode(prevCode)
    setSavedChapterMindmap(false)
    lastEmittedCodeRef.current = prevCode
    onDraftCodeChange?.(prevCode)
  }

  const handleVisualRedo = () => {
    if (editFuture.length === 0) return
    const [nextCode, ...rest] = editFuture
    setEditFuture(rest)
    setEditPast(p => [...p.slice(-39), effectiveCode])
    setEditedCode(nextCode)
    setSavedChapterMindmap(false)
    lastEmittedCodeRef.current = nextCode
    onDraftCodeChange?.(nextCode)
  }
  const toggleCollapse = (id: string) => {
    setCollapsedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const hasCollapsed = collapsedIds.size > 0
  const toggleAllBranches = () => {
    if (!parsedMindmap) return
    if (collapsedIds.size > 0) {
      setCollapsedIds(new Set())
    } else {
      setCollapsedIds(new Set(parsedMindmap.children.filter(c => c.children.length > 0).map(c => c.id)))
    }
  }

  useEffect(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
    const obs = new MutationObserver(() => setDark(isDarkMode()))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mx-theme', 'data-theme', 'class'] })
    return () => obs.disconnect()
  }, [])

  useEffect(() => () => {
    if (copyTimer.current) window.clearTimeout(copyTimer.current)
  }, [])

  // Mermaid rendering effect (skipped when rendered natively by MindmapCanvas)
  useEffect(() => {
    if (kind !== 'mermaid' || mode !== 'preview' || streaming || parsedMindmap) return
    let cancelled = false
    const source = normalizeMermaidSource(lang, code)
    if (!source) return
    setRenderError('')
    void loadMermaid().then(async mod => {
      if (cancelled) return
      const mermaid = mod.default
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: dark
          ? {
              darkMode: true,
              background: '#1C1A17',
              primaryColor: '#2A2621',
              primaryTextColor: '#EEEAE2',
              primaryBorderColor: '#4A453D',
              secondaryColor: '#233228',
              secondaryTextColor: '#DCE8DF',
              secondaryBorderColor: '#4E7A5B',
              tertiaryColor: '#342A1E',
              tertiaryTextColor: '#F2E5D0',
              tertiaryBorderColor: '#98610F',
              lineColor: '#8A857C',
              textColor: '#EEEAE2',
              mainBkg: '#25231F',
              nodeBorder: '#524D45',
              cScale0: '#2E2B26',
              cScale1: '#233429',
              cScale2: '#362A1D',
              cScale3: '#27303C',
              cScale4: '#35252A',
              cScale5: '#2E2A36',
              cScaleLabel0: '#EEEAE2',
              cScaleLabel1: '#DCECE0',
              cScaleLabel2: '#F5E6CE',
              cScaleLabel3: '#DCE7F4',
              cScaleLabel4: '#F3DDE2',
              cScaleLabel5: '#E8E2F4',
            }
          : {
              darkMode: false,
              background: '#FBFAF6',
              primaryColor: '#EEEAE2',
              primaryTextColor: '#171614',
              primaryBorderColor: '#C9C3B8',
              secondaryColor: '#E5EDE6',
              secondaryTextColor: '#1D3324',
              secondaryBorderColor: '#95BA9B',
              tertiaryColor: '#F5ECDC',
              tertiaryTextColor: '#4D3208',
              tertiaryBorderColor: '#D4B07A',
              lineColor: '#8C867B',
              textColor: '#171614',
              mainBkg: '#FBFAF6',
              nodeBorder: '#C9C3B8',
              cScale0: '#EEEAE2',
              cScale1: '#E5EDE6',
              cScale2: '#F5ECDC',
              cScale3: '#E7EEF4',
              cScale4: '#F3E6E4',
              cScale5: '#ECE8F3',
              cScaleLabel0: '#171614',
              cScaleLabel1: '#1D3324',
              cScaleLabel2: '#4D3208',
              cScaleLabel3: '#1B344B',
              cScaleLabel4: '#512026',
              cScaleLabel5: '#32264A',
            },
        fontFamily: 'Inter Variable, Inter, -apple-system, PingFang SC, Microsoft YaHei, sans-serif',
      })
      const renderId = `mx-mmd-${uid}-${Math.random().toString(36).slice(2, 7)}`
      const result = await mermaid.render(renderId, source)
      if (cancelled) return
      setSvg(sanitizeSvg(result.svg))
      setRenderError('')
    }).catch(() => {
      if (cancelled) return
      setSvg('')
      setRenderError(tr('图表语法未能解析，已显示源码'))
    })
    return () => { cancelled = true }
  }, [kind, lang, code, mode, streaming, dark, uid, parsedMindmap])

  // HTML sandbox blob URL + height listener
  const blobUrl = useMemo(() => {
    if (kind !== 'html' || mode !== 'preview' || streaming) return ''
    if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return ''
    const html = buildSandboxedHtml(code, lang, uid, dark)
    return URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }))
  }, [kind, mode, streaming, code, lang, uid, dark])

  useEffect(() => () => {
    if (blobUrl && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(blobUrl)
  }, [blobUrl])

  useEffect(() => {
    if (kind !== 'html' || mode !== 'preview') return
    const onMessage = (event: MessageEvent) => {
      const frameWindow = iframeRef.current?.contentWindow
      if (!frameWindow || event.source !== frameWindow) return
      const data = event.data as { type?: string; id?: string; height?: number } | null
      if (data?.type === 'mx-visual-height' && data.id === uid && typeof data.height === 'number' && Number.isFinite(data.height)) {
        setFrameHeight(Math.max(180, Math.min(760, Math.ceil(data.height) + 12)))
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [kind, mode, uid])

  useEffect(() => {
    if (!expanded) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExpanded(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [expanded])

  const copySource = () => {
    void navigator.clipboard?.writeText(effectiveCode).then(() => {
      setCopied(true)
      if (copyTimer.current) window.clearTimeout(copyTimer.current)
      copyTimer.current = window.setTimeout(() => setCopied(false), 1400)
    })
  }

  const saveMindmapBack = async () => {
    if (!onSaveMindmap || savingChapterMindmap || !parsedMindmap) return
    setSavingChapterMindmap(true)
    try {
      const normalized = normalizeMermaidSource(lang, effectiveCode)
      await onSaveMindmap(normalized)
      setSavedChapterMindmap(true)
      toast.success(saveMindmapLabel ? tr('已保存思维导图修改') : tr('已保存回本章导图，全书总导图已同步更新'))
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tr('保存导图失败，请稍后重试'))
    } finally {
      setSavingChapterMindmap(false)
    }
  }

  const downloadSvg = () => {
    const output = parsedMindmap
      ? buildMindmapSvgString(parsedMindmap, collapsedIds, dark, mindmapMode, parsedMindmapRelations)
      : svg
    if (!output) return
    const url = URL.createObjectURL(new Blob([output], { type: 'image/svg+xml;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = parsedMindmap ? `maieutor-mindmap-${uid}.svg` : `maieutor-diagram-${lang || 'chart'}.svg`
    a.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const badgeLabel = kind === 'mermaid'
    ? detectMermaidBadge(lang, effectiveCode, Boolean(parsedMindmap))
    : (lang === 'svg' ? tr('SVG 图形') : (lang === 'visual-html' || lang === 'html-preview' ? tr('交互卡片') : tr('HTML 图卡')))

  const showVisual = (parsedMindmap || mode === 'preview') && !streaming && !renderError
  const block: ChatDraggableBlock = kind === 'mermaid'
    ? {
        kind: parsedMindmap ? 'mindmap' : 'mermaid',
        markdown: `\`\`\`${parsedMindmap ? 'mindmap' : 'mermaid'}\n${normalizeMermaidSource(lang, effectiveCode)}\n\`\`\``,
        title: parsedMindmap?.label,
      }
    : { kind: 'html', markdown: `\`\`\`${lang || 'visual-html'}\n${effectiveCode.trim()}\n\`\`\`` }
  const drag = useBlockHeaderDrag(streaming ? null : block)
  const compact = compactMindmap && parsedMindmap && !expanded
  const showTools = !compact || toolsOpen || editingMindmap

  return (
    <>
      {expanded && (
        <div
          className={s.expandedScrim}
          aria-hidden
          onClick={() => setExpanded(false)}
        />
      )}
      <div className={expanded ? `${s.card} ${s.expanded}` : s.card} data-compact={compact || undefined} data-no-recall-hotkeys="" data-mx-drag-card="">
      <div className={s.toolbar} {...drag}>
        {compactMindmap?.title ?? <span className={s.badge}>{badgeLabel}</span>}
        {streaming && (
          <span className={s.status}>
            <Loader2 size={12} className={s.spinner} aria-hidden />
            {tr('生成中…')}
          </span>
        )}
        {renderError && <span className={s.error}>{renderError}</span>}
        <div className={s.actions}>
          {compact && !editingMindmap && (
            <button type="button" className={s.toolBtn} aria-expanded={toolsOpen} data-active={toolsOpen || undefined}
              onClick={() => setToolsOpen(open => !open)}>{tr('导图工具')}</button>
          )}
          {showTools && <>
          {compactMindmap?.actions}
          {parsedMindmap ? (
            <MindmapLayoutSwitch mode={mindmapMode} onChange={setMindmapMode} />
          ) : onRequestSourceEdit ? (
            <button
              type="button"
              className={s.toolBtn}
              onClick={onRequestSourceEdit}
              title={tr('编辑源码')}
            >
              <Code2 size={12} aria-hidden />
              <span>{tr('源码')}</span>
            </button>
          ) : (
            <div className={s.tabs} role="tablist" aria-label={tr('切换视图')}>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'preview'}
                className={mode === 'preview' ? `${s.tab} ${s.tabActive}` : s.tab}
                onClick={() => setMode('preview')}
              >
                <Eye size={13} aria-hidden />
                <span>{tr('预览')}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'code'}
                className={mode === 'code' ? `${s.tab} ${s.tabActive}` : s.tab}
                onClick={() => setMode('code')}
              >
                <Code2 size={13} aria-hidden />
                <span>{tr('源码')}</span>
              </button>
            </div>
          )}
          {kind === 'mermaid' && showVisual && (parsedMindmap || svg) && (
            <>
              {parsedMindmap && (
                <>
                  <button
                    type="button"
                    className={s.toolBtn}
                    onClick={toggleAllBranches}
                  >
                    {hasCollapsed ? tr('展开全部') : tr('仅看主干')}
                  </button>
                  {!externalEditing && (
                    <button
                      type="button"
                      className={s.toolBtn}
                      data-active={editingMindmap || undefined}
                      onClick={onRequestExternalEdit ?? (() => setEditingMindmap(v => !v))}
                      title={tr('图形化编辑思维导图节点与分支')}
                    >
                      <Pencil size={12} aria-hidden />
                      <span>{editingMindmap ? tr('收起编辑') : tr('编辑导图')}</span>
                    </button>
                  )}
                  {onSaveMindmap && (
                    <button
                      type="button"
                      className={s.mindmapSaveBtn}
                      disabled={savingChapterMindmap}
                      onClick={() => void saveMindmapBack()}
                      title={saveMindmapLabel || tr('保存为本章定稿导图，自动合并进全书总导图')}
                    >
                      {savedChapterMindmap ? <Check size={12} aria-hidden /> : <Save size={12} aria-hidden />}
                      <span>{savedChapterMindmap ? tr('已保存') : (saveMindmapLabel || (editingMindmap ? tr('保存回本章导图') : tr('存为本章导图')))}</span>
                    </button>
                  )}
                  {editingMindmap && !externalEditing && editedCode !== code && (
                    <button type="button" className={s.toolBtn} onClick={() => {
                      setEditedCode(code)
                      setEditPast([])
                      setEditFuture([])
                      setSavedChapterMindmap(false)
                      onDraftCodeChange?.(code)
                    }}>
                      {tr('恢复原文')}
                    </button>
                  )}
                </>
              )}
              <button type="button" className={s.iconBtn} title={tr('重置视图')} aria-label={tr('重置视图')}
                onClick={() => canvasRef.current?.fitView()}>
                <RotateCcw size={13} aria-hidden />
              </button>
              <span className={s.actionSep} aria-hidden />
              <button type="button" className={s.iconBtn} title={tr('导出 SVG')} aria-label={tr('导出 SVG')}
                onClick={downloadSvg}>
                <Download size={13} aria-hidden />
              </button>
            </>
          )}
          {kind === 'html' && !embeddedInEditor && !streaming && (
            <button type="button" className={s.toolBtn} onClick={() => requestInsertBlockToNotes(block)}>
              <NotebookPen size={12} aria-hidden />
              <span>{tr('移入笔记')}</span>
            </button>
          )}
          <button type="button" className={s.iconBtn} title={copied ? tr('已复制') : tr('复制源码')}
            aria-label={copied ? tr('已复制') : tr('复制源码')} onClick={copySource}>
            {copied ? <Check size={13} aria-hidden /> : <Copy size={13} aria-hidden />}
          </button>
          </>}
          <button type="button" className={s.iconBtn} title={expanded ? tr('退出全屏') : tr('全屏查看')}
            aria-label={expanded ? tr('退出全屏') : tr('全屏查看')} onClick={() => setExpanded(v => !v)}>
            {expanded ? <Minimize2 size={13} aria-hidden /> : <Maximize2 size={13} aria-hidden />}
          </button>
        </div>
      </div>

      {showVisual ? (
        kind === 'mermaid' ? (
          parsedMindmap ? (
            <MindmapCanvas
              ref={canvasRef}
              root={parsedMindmap}
              relations={parsedMindmapRelations}
              dark={dark}
              mode={mindmapMode}
              expanded={expanded}
              collapsedIds={collapsedIds}
              onToggleCollapse={toggleCollapse}
              resolveImageSrc={resolveImageSrc}
              onOpenMaterial={onOpenMaterial}
              editable={isVisualCanvasEditable}
              onRequestEdit={() => {
                if (onRequestExternalEdit) {
                  onRequestExternalEdit()
                } else {
                  setEditingMindmap(true)
                }
              }}
              onChangeGraph={handleVisualGraphChange}
              canUndo={editPast.length > 0}
              canRedo={editFuture.length > 0}
              onUndo={handleVisualUndo}
              onRedo={handleVisualRedo}
            />
          ) : svg ? (
            <MermaidCanvas key={`${expanded}:${code}`} ref={canvasRef} svg={svg} />
          ) : (
            <div className={s.loading}>
              <Loader2 size={15} className={s.spinner} aria-hidden />
              <span>{tr('正在渲染图表…')}</span>
            </div>
          )
        ) : (
          <div className={s.frameWrap}>
            {blobUrl ? (
              <iframe
                ref={iframeRef}
                title={tr('图文预览')}
                src={blobUrl}
                sandbox="allow-scripts"
                referrerPolicy="no-referrer"
                className={s.iframe}
                style={{ height: expanded ? 'calc(100dvh - 76px)' : `${frameHeight}px` }}
              />
            ) : (
              <div className={s.loading}>{tr('当前环境不支持沙箱预览，请切换到源码查看')}</div>
            )}
          </div>
        )
      ) : (streaming && kind === 'html' && mode === 'preview') ? (
        <div className={s.streamingCard} role="status" aria-live="polite">
          <div className={s.streamingHead}>
            <Loader2 size={14} className={s.spinner} aria-hidden />
            <span>{tr('正在构建交互卡片…')}</span>
          </div>
          <div className={s.streamingSkeleton} aria-hidden>
            <div className={s.skelRow} />
            <div className={s.skelInput} />
            <div className={s.skelInput} />
            <div className={s.skelKpis}>
              <div className={s.skelKpi} />
              <div className={s.skelKpi} />
            </div>
            <div className={s.skelBar} />
          </div>
        </div>
      ) : (
        <pre className={s.codePre}>{children}</pre>
      )}
    </div>
    </>
  )
}
