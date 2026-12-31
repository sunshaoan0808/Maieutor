import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Crop, FileText, Loader2, Maximize2, Minimize2, Search, Sparkles, Square, Volume2, X, ZoomIn, ZoomOut } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { materialFileUrl } from '../../services/materialApi'
import { getPageCrops, type PageCropBox } from '../../services/insightApi'
import { captureApiSession } from '../../services/sessionScope'
import { Button } from '../../ui'
import { matchPage, normalizeSearchText, SEARCH_HIT_LIMIT, type PdfSearchHit } from './pdfSearch'
import { normalizeRects } from './readerLocator'
import { useSpeech } from './useSpeech'
import s from './pdfViewer.module.css'

export interface PdfPageMark {
  id: number
  page: number
  /** 归一化矩形（0..1），相对本页渲染宽高 */
  rects: readonly (readonly [number, number, number, number])[]
  color: string
}

interface PdfViewerProps {
  materialId: number
  /** Optional custom PDF endpoint (e.g. preview-pdf for Word/PPT original layout). */
  sourceUrl?: string
  /** Auto-fallback to extracted text silently when preview PDF is unavailable (404). */
  autoFallbackOn404?: boolean
  targetPage?: number | null
  targetPageKey?: number
  onPageChange?: (page: number, total: number) => void
  onFallbackText?: () => void
  onSelection?: (text: string, page: number) => void
  /** 本页要高亮的矩形（父级已按页过滤） */
  marks?: PdfPageMark[]
  /** 选区带矩形时优先走它，父级据此写 locator */
  onSelectRange?: (payload: { page: number; text: string; rects: [number, number, number, number][] }) => void
  onAskCurrentPage?: (payload: { blob: Blob; page: number; totalPages: number }) => void | Promise<void>
  /** Let the material reader own vertical scrolling; side panels keep an internal stage. */
  embedded?: boolean
}

type PdfModule = typeof import('pdfjs-dist')
type PdfDocumentProxy = Awaited<ReturnType<PdfModule['getDocument']>['promise']>

let pdfjsPromise: Promise<PdfModule> | null = null
async function loadPdfjs(): Promise<PdfModule> {
  if (!pdfjsPromise) {
    pdfjsPromise = import('pdfjs-dist').then(mod => {
      // ?v= 用来破“曾经以 application/octet-stream 缓存一年”的旧 worker：
      // 旧客户端拿到的 immutable 缓存会让 nosniff 拒绝执行，阅读器直接报错。
      mod.GlobalWorkerOptions.workerSrc = new URL(
        'pdfjs-dist/build/pdf.worker.min.mjs',
        import.meta.url,
      ).toString() + '?v=mt2'
      return mod
    })
  }
  return pdfjsPromise
}

export function PdfCanvasViewer({ materialId, sourceUrl, autoFallbackOn404 = false, targetPage, targetPageKey, onPageChange, onFallbackText, onSelection, marks, onSelectRange, onAskCurrentPage, embedded = false }: PdfViewerProps) {
  const [doc, setDoc] = useState<PdfDocumentProxy | null>(null)
  const [numPages, setNumPages] = useState(0)
  const [page, setPage] = useState(1)
  const [pageInput, setPageInput] = useState('1')
  const [scale, setScale] = useState(1.1)
  const [loading, setLoading] = useState(true)
  const [rendering, setRendering] = useState(false)
  const [capturing, setCapturing] = useState(false)
  const [error, setError] = useState('')
  const [stageWidth, setStageWidth] = useState(0)
  const [frameSize, setFrameSize] = useState({ w: 0, h: 0 })
  const [pageCrops, setPageCrops] = useState<Record<string, PageCropBox>>({})
  const [cropEnabled, setCropEnabled] = useState(true)
  const [blankSkipped, setBlankSkipped] = useState(0)
  const [immersive, setImmersive] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [searchHits, setSearchHits] = useState<PdfSearchHit[]>([])
  const [searching, setSearching] = useState(false)
  const [searchCursor, setSearchCursor] = useState(0)
  const pageTextRef = useRef<Map<number, string>>(new Map())
  const {
    supported: speechSupported,
    speaking: speechSpeaking,
    speak: speakText,
    stop: stopSpeech,
    currentSentence: speechSentence,
  } = useSpeech()

  // PDF 每页正文包围盒：服务端算过一次就落库，这里只取不算。
  useEffect(() => {
    let cancelled = false
    setPageCrops({})
    void getPageCrops(materialId)
      .then(res => { if (!cancelled && res.enabled) setPageCrops(res.pages ?? {}) })
      .catch(() => { /* 裁边是增强，取不到就按整页显示 */ })
    return () => { cancelled = true }
  }, [materialId])

  // 翻页或换材料时停止朗读，避免继续读上一页。
  useEffect(() => {
    stopSpeech()
  }, [page, materialId, stopSpeech])

  const stageRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const textLayerRef = useRef<HTMLDivElement | null>(null)
  const marksLayerRef = useRef<HTMLDivElement | null>(null)
  const docMaterialRef = useRef<number | null>(null)
  const renderSettledRef = useRef<Promise<void>>(Promise.resolve())
  const autoSkipRef = useRef(0)
  const viewportSizeRef = useRef<{ w: number; h: number }>({ w: 0, h: 0 })

  // 全屏沉浸时锁住背后的页面滚动，退出时还原（手机上尤其重要，否则滑动会带动整页）。
  useEffect(() => {
    if (!immersive) return
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = prev }
  }, [immersive])

  useEffect(() => {
    let active = true
    let loadedDoc: PdfDocumentProxy | null = null
    let loadingTask: ReturnType<PdfModule['getDocument']> | null = null
    const session = captureApiSession()
    const abort = new AbortController()
    const onSessionAbort = () => abort.abort()
    session.signal.addEventListener('abort', onSessionAbort)

    setLoading(true)
    setError('')
    setDoc(null)
    autoSkipRef.current = 0
    setBlankSkipped(0)
    setPage(1)
    setPageInput('1')
    setNumPages(0)
    setScale(1.1)
    setStageWidth(0)
    setRendering(false)

    const headers: Record<string, string> = {}
    if (session.userId !== null) headers['X-Mnemox-User-Id'] = String(session.userId)

    void (async () => {
      const pdfjs = await loadPdfjs()
      if (!active || abort.signal.aborted) return
      // 之前是整包 fetch + arrayBuffer：扫描版教材 40MB，手机上要长时间白屏，
      // 内存峰值也高。改成 pdf.js 的 range 模式（后端支持 206 Partial Content）。
      // 注意：不先告诉 pdf.js 文件大小，它首包会走无 Range 的普通 GET，等于又把
      // 40MB 整本拖下来（实测 40387439 字节）。先发一个 bytes=0-0 的探针，
      // 拿 Content-Range 里的总长度传进去，pdf.js 才会一上来就按分片取。
      const fileUrl = sourceUrl || materialFileUrl(materialId)
      const probe = await fetch(fileUrl, {
        credentials: 'include',
        headers: { ...headers, Range: 'bytes=0-0' },
        signal: abort.signal,
      })
      if (!probe.ok) {
        if (probe.status === 404 && autoFallbackOn404 && onFallbackText) {
          if (active && !abort.signal.aborted) onFallbackText()
          return
        }
        throw Object.assign(new Error(`HTTP ${probe.status}`), { status: probe.status })
      }
      // 某些代理/测试桩不返回 headers，缺了只退化成不带 length 的普通加载。
      const totalBytes = Number((probe.headers?.get('content-range') || '').split('/')[1]) || 0
      if (!active || abort.signal.aborted) return
      loadingTask = pdfjs.getDocument({
        url: fileUrl,
        ...(totalBytes > 0 ? { length: totalBytes } : {}),
        withCredentials: true,
        httpHeaders: headers,
        rangeChunkSize: 1024 * 1024,
        disableAutoFetch: true,
        // 必须关掉 streaming：pdf.js 默认会一边流式读整本、一边发 range 请求，
        // 等于还是把 40MB 全拖下来（实测 40387439 字节）。关掉后它在拿到响应头、
        // 确认服务端支持 Range 时就 abort 整本 GET，只按分片取。
        disableStream: true,
      })
      const pdfDoc = await loadingTask.promise
      if (!active) {
        void pdfDoc.destroy()
        return
      }
      loadedDoc = pdfDoc
      docMaterialRef.current = materialId
      setDoc(pdfDoc)
      setNumPages(pdfDoc.numPages)
      const initial = targetPage && targetPage >= 1
        ? Math.min(pdfDoc.numPages, Math.floor(targetPage))
        : 1
      setPage(initial)
      setPageInput(String(initial))
      onPageChange?.(initial, pdfDoc.numPages)
    })()
      .catch(err => {
        if (!active || abort.signal.aborted) return
        console.error('[pdf] 加载原件失败', err)
        const msg = (err instanceof Error ? err.message : '') || ''
        const status = (err as { status?: number }).status
        setError(status === 404 || /404/.test(msg) ? tr('未找到 PDF 原件文件') : tr('无法渲染 PDF 原件'))
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
      session.signal.removeEventListener('abort', onSessionAbort)
      abort.abort()
      docMaterialRef.current = null
      if (loadedDoc) void loadedDoc.destroy()
      else if (loadingTask) void loadingTask.destroy()
    }
  }, [materialId])

  useEffect(() => {
    if (!doc || !targetPage || targetPage < 1) return
    const clamped = Math.max(1, Math.min(doc.numPages, Math.floor(targetPage)))
    setPage(clamped)
    setPageInput(String(clamped))
  }, [doc, targetPage, targetPageKey])

  useEffect(() => {
    const stage = stageRef.current
    if (!stage) return
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const measure = () => {
      if (active) setStageWidth(stage.clientWidth)
    }
    measure()
    const observer = new ResizeObserver(() => {
      clearTimeout(timer)
      timer = setTimeout(measure, 100)
    })
    observer.observe(stage)
    return () => {
      active = false
      clearTimeout(timer)
      observer.disconnect()
    }
  }, [loading, error, materialId])

  useEffect(() => {
    if (!doc || docMaterialRef.current !== materialId || stageWidth <= 28 || !canvasRef.current || !textLayerRef.current) return
    let cancelled = false
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null
    let textLayerCancel: (() => void) | null = null

    setRendering(true)
    onPageChange?.(page, doc.numPages)

    const previousRender = renderSettledRef.current
    const work = doc.getPage(page).then(async pdfPage => {
      // Cancellation is asynchronous in pdf.js. Do not reuse the canvas until
      // the preceding render has actually settled.
      await previousRender
      if (cancelled || !canvasRef.current || !textLayerRef.current) return
      const pdfjs = await loadPdfjs()
      if (cancelled || !canvasRef.current || !textLayerRef.current) return

      const baseViewport = pdfPage.getViewport({ scale: 1 })
      const fitScale = (stageWidth - 28) / baseViewport.width
      const effectiveScale = Math.min(3, fitScale * scale)
      const viewport = pdfPage.getViewport({ scale: effectiveScale })

      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const canvas = canvasRef.current
      canvas.width = Math.floor(viewport.width * dpr)
      canvas.height = Math.floor(viewport.height * dpr)
      canvas.style.width = `${Math.floor(viewport.width)}px`
      canvas.style.height = `${Math.floor(viewport.height)}px`

      const ctx = canvas.getContext('2d')
      if (!ctx) return
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

      renderTask = pdfPage.render({ canvasContext: ctx, viewport })
      await renderTask.promise
      if (cancelled || !textLayerRef.current) return

      const layerEl = textLayerRef.current
      layerEl.innerHTML = ''
      layerEl.style.width = `${Math.floor(viewport.width)}px`
      layerEl.style.height = `${Math.floor(viewport.height)}px`
      layerEl.style.setProperty('--scale-factor', String(viewport.scale))

      const textContent = await pdfPage.getTextContent()
      if (cancelled) return
      const textLayer = new pdfjs.TextLayer({
        textContentSource: textContent,
        container: layerEl,
        viewport,
      })
      textLayerCancel = () => textLayer.cancel()
      await textLayer.render()
      if (cancelled) return

      // 高亮覆盖层交给 paintMarks：marks 变化不重渲染 canvas，只重画这些小块。
      viewportSizeRef.current = {
        w: Math.floor(viewport.width),
        h: Math.floor(viewport.height),
      }
      setFrameSize({ w: Math.floor(viewport.width), h: Math.floor(viewport.height) })
      paintMarksRef.current()

      // 很多扫描版教材第 1 页是空白封面（SMT 那本 460 页，第 1 页就是白页）。
      // 停在纯白页会让人以为「加载失败」，所以首屏若既没文字也没墨迹，
      // 自动往后跳，最多跳两页。
      if (autoSkipRef.current < 2 && page <= 2 && textContent.items.length === 0 && !cancelled) {
        const w = canvas.width
        const h = canvas.height
        let ink = 0
        try {
          const data = ctx.getImageData(0, 0, w, h).data
          for (let i = 0; i < data.length; i += 64) {
            if (data[i] < 245 || data[i + 1] < 245 || data[i + 2] < 245) ink++
          }
        } catch {
          // 读不到像素（画布被污染 / 环境不支持）时不能当成「白页」去跳，
          // 否则会把正常页面白白跳过。
          ink = 999
        }
        if (ink < 20 && page < doc.numPages) {
          autoSkipRef.current += 1
          setBlankSkipped(page)
          setPage(page + 1)
          setPageInput(String(page + 1))
          onPageChange?.(page + 1, doc.numPages)
          return
        }
      }
    }).catch(() => {
      // Cancelled page switch or transient render abort
    }).finally(() => {
      if (!cancelled) setRendering(false)
    })
    renderSettledRef.current = work

    return () => {
      cancelled = true
      try { renderTask?.cancel() } catch { /* ignore */ }
      try { textLayerCancel?.() } catch { /* ignore */ }
    }
  }, [doc, page, scale, stageWidth, materialId])

  /**
   * 归一化矩形 × 本页渲染尺寸 = 绝对定位小块。只操作覆盖层，不动 textLayer，
   * 所以字符位置与命中测试都不受影响；marks 变化时独立重画，不必重渲染 canvas。
   */
  const paintMarks = useCallback(() => {
    const overlay = marksLayerRef.current
    const { w, h } = viewportSizeRef.current
    if (!overlay || !w || !h) return
    overlay.style.width = `${w}px`
    overlay.style.height = `${h}px`
    overlay.replaceChildren()
    for (const mark of (marks ?? []).filter(m => m.page === page)) {
      for (const [x, y, rectW, rectH] of mark.rects) {
        const tile = document.createElement('div')
        tile.className = `pdfMark pdfMark-${/^[a-z]{2,16}$/i.test(mark.color) ? mark.color.toLowerCase() : 'amber'}`
        tile.style.left = `${x * 100}%`
        tile.style.top = `${y * 100}%`
        tile.style.width = `${rectW * 100}%`
        tile.style.height = `${rectH * 100}%`
        overlay.appendChild(tile)
      }
    }
  }, [marks, page])

  const paintMarksRef = useRef(paintMarks)
  useEffect(() => {
    paintMarksRef.current = paintMarks
  }, [paintMarks])

  useEffect(() => {
    paintMarks()
  }, [paintMarks])

  const goTo = (nextPage: number) => {
    if (!numPages) return
    const clamped = Math.max(1, Math.min(numPages, Math.floor(nextPage)))
    setPage(clamped)
    setPageInput(String(clamped))
  }

  /** Text of one page, cached: searching a 400-page book must not re-parse pages. */
  const pageText = async (target: PdfDocumentProxy, pageNumber: number): Promise<string> => {
    const cached = pageTextRef.current.get(pageNumber)
    if (cached !== undefined) return cached
    const pdfPage = await target.getPage(pageNumber)
    const content = await pdfPage.getTextContent()
    const text = normalizeSearchText(
      content.items.map(item => ('str' in item ? item.str : '')).join(' '),
    )
    pageTextRef.current.set(pageNumber, text)
    return text
  }

  /** 当前页可朗读文本：复用检索缓存，避免重复解析 PDF。 */
  const currentPageText = async (): Promise<string> => {
    if (!doc) return ''
    return pageText(doc, page)
  }

  const readCurrentPage = async () => {
    if (speechSpeaking) {
      stopSpeech()
      return
    }
    const text = await currentPageText()
    if (!text.trim()) return
    speakText(text)
  }

  /** Scan every page for the query and jump to the first hit. */
  const runSearch = async (raw: string) => {
    const needle = normalizeSearchText(raw).toLowerCase()
    if (!doc || needle.length < 2) {
      setSearchHits([])
      setSearchCursor(0)
      return
    }
    setSearching(true)
    const hits: PdfSearchHit[] = []
    try {
      for (let current = 1; current <= doc.numPages && hits.length < SEARCH_HIT_LIMIT; current += 1) {
        const text = await pageText(doc, current)
        hits.push(...matchPage(text, current, needle, SEARCH_HIT_LIMIT - hits.length))
      }
    } finally {
      setSearchHits(hits)
      setSearchCursor(0)
      setSearching(false)
      if (hits[0]) goTo(hits[0].page)
    }
  }

  const stepSearch = (delta: number) => {
    if (!searchHits.length) return
    const next = (searchCursor + delta + searchHits.length) % searchHits.length
    setSearchCursor(next)
    goTo(searchHits[next].page)
  }

  const closeSearch = () => {
    setSearchOpen(false)
    setSearchQuery('')
    setSearchHits([])
    setSearchCursor(0)
  }

  const reportSelection = () => {
    const layer = textLayerRef.current
    if (!layer || (!onSelection && !onSelectRange)) return
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return
    const anchor = sel.anchorNode
    if (!anchor || !layer.contains(anchor)) return
    const picked = sel.toString().replace(/\s+/g, ' ').trim()
    if (picked.length < 2) return

    if (onSelectRange) {
      const box = layer.getBoundingClientRect()
      const rects = normalizeRects(sel.getRangeAt(0).getClientRects(), box.width, box.height, {
        left: box.left,
        top: box.top,
      })
      if (rects.length > 0) {
        onSelectRange({ page, text: picked.slice(0, 1200), rects: rects.map(r => [r[0], r[1], r[2], r[3]]) })
        return
      }
    }
    onSelection?.(picked.slice(0, 1200), page)
  }

  const handleAskCurrentPage = async () => {
    if (!onAskCurrentPage || capturing || loading || rendering || !canvasRef.current) return
    setCapturing(true)
    try {
      const canvas = canvasRef.current
      const blob = await new Promise<Blob | null>(resolve => {
        if (typeof canvas.toBlob === 'function') {
          canvas.toBlob(resolve, 'image/jpeg', 0.88)
        } else {
          resolve(null)
        }
      })
      if (!blob) return
      await onAskCurrentPage({ blob, page, totalPages: numPages })
    } finally {
      setCapturing(false)
    }
  }

  if (loading) {
    return <div className={s.state}>{tr('正在加载 PDF 原件…')}</div>
  }

  if (error) {
    return (
      <div className={s.state}>
        <p>{error}</p>
        {onFallbackText && (
          <Button size="sm" variant="secondary" icon={<FileText />} onClick={onFallbackText}>
            {tr('查看提取文本')}
          </Button>
        )}
      </div>
    )
  }

  const activeCrop = cropEnabled ? (pageCrops[String(page)] ?? null) : null
  const hasCrops = Object.keys(pageCrops).length > 0

  return (
    <div className={s.wrap} data-embedded={embedded || undefined} data-immersive={immersive || undefined}>
      <div className={s.bar}>
        <div className={s.group}>
          <button
            type="button"
            className={s.btn}
            disabled={page <= 1}
            aria-label={tr('上一页')}
            onClick={() => goTo(page - 1)}
          >
            <ChevronLeft size={14} aria-hidden />
          </button>
          <form
            className={s.pageForm}
            onSubmit={e => {
              e.preventDefault()
              const parsed = Number(pageInput)
              if (Number.isFinite(parsed)) goTo(parsed)
              else setPageInput(String(page))
            }}
          >
            <input
              type="text"
              inputMode="numeric"
              aria-label={tr('当前页码')}
              className={s.pageInput}
              value={pageInput}
              onChange={e => setPageInput(e.target.value)}
              onBlur={() => setPageInput(String(page))}
            />
            <span className={s.pageTotal}>/ {numPages}</span>
          </form>
          <button
            type="button"
            className={s.btn}
            disabled={page >= numPages}
            aria-label={tr('下一页')}
            onClick={() => goTo(page + 1)}
          >
            <ChevronRight size={14} aria-hidden />
          </button>
        </div>

        <div className={s.group}>
          <button
            type="button"
            className={s.btn}
            disabled={scale <= 0.65}
            aria-label={tr('缩小页面')}
            onClick={() => setScale(v => Math.max(0.6, +(v - 0.15).toFixed(2)))}
          >
            <ZoomOut size={14} aria-hidden />
          </button>
          <button
            type="button"
            className={s.scaleLabel}
            title={tr('重置缩放')}
            onClick={() => setScale(1.0)}
          >
            {Math.round(scale * 100)}%
          </button>
          <button
            type="button"
            className={s.btn}
            disabled={scale >= 2.2}
            aria-label={tr('放大页面')}
            onClick={() => setScale(v => Math.min(2.2, +(v + 0.15).toFixed(2)))}
          >
            <ZoomIn size={14} aria-hidden />
          </button>
          {hasCrops && (
            <button
              type="button"
              className={s.btn}
              data-active={cropEnabled ? 'true' : undefined}
              aria-pressed={cropEnabled}
              aria-label={cropEnabled ? tr('关闭自动裁边') : tr('开启自动裁边')}
              title={tr('自动裁边：去掉扫描页四周空白')}
              onClick={() => setCropEnabled(v => !v)}
            >
              <Crop size={14} aria-hidden />
            </button>
          )}
        </div>
        {rendering && <span className={s.hint}>{trf('第 {0} 页渲染中…', [page])}</span>}
        {!rendering && blankSkipped > 0 && (
          <span className={s.hint}>{trf('已跳过空白封面（第 {0} 页）', [blankSkipped])}</span>
        )}
        {onAskCurrentPage && (
          <button
            type="button"
            className={s.askPageBtn}
            disabled={loading || rendering || capturing || numPages === 0}
            onClick={() => void handleAskCurrentPage()}
          >
            {capturing ? <Loader2 size={13} className={s.spin} aria-hidden /> : <Sparkles size={13} aria-hidden />}
            <span>{capturing ? tr('正在截取当前页…') : tr('让教练看当前页')}</span>
          </button>
        )}
        {speechSupported && (
          <Button
            size="sm"
            variant="secondary"
            icon={speechSpeaking ? <Square size={13} /> : <Volume2 size={13} />}
            aria-pressed={speechSpeaking}
            disabled={numPages === 0}
            onClick={() => void readCurrentPage()}
          >
            {tr(speechSpeaking ? '停止' : '朗读')}
          </Button>
        )}
        <button
          type="button"
          className={s.btn}
          aria-label={tr('在文档中检索')}
          aria-pressed={searchOpen}
          onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
        >
          <Search size={14} aria-hidden />
        </button>
        <button
          type="button"
          className={s.btn}
          aria-label={immersive ? tr('退出全屏阅读') : tr('全屏阅读')}
          aria-pressed={immersive}
          onClick={() => {
            // 进全屏先回到 100%（贴合宽度），避免默认 110% 在窄屏上把右边切掉。
            if (!immersive) setScale(1)
            setImmersive(v => !v)
          }}
        >
          {immersive ? <Minimize2 size={14} aria-hidden /> : <Maximize2 size={14} aria-hidden />}
        </button>
      </div>

      {speechSpeaking && (
        <div className={s.speechBar} role="status" aria-live="polite" data-testid="speech-bar">
          <span className={s.speechText}>
            {speechSentence
              ? trf('正在朗读：{0}', [speechSentence])
              : tr('准备朗读本页…')}
          </span>
          <button type="button" className={s.speechStop} onClick={stopSpeech}>
            {tr('停止')}
          </button>
        </div>
      )}

      {searchOpen && (
        <div className={s.searchBar} role="search">
          <input
            autoFocus
            className={s.searchInput}
            value={searchQuery}
            placeholder={tr('检索全文，回车开始')}
            aria-label={tr('检索全文')}
            onChange={e => {
              setSearchQuery(e.target.value)
              if (!e.target.value.trim()) {
                setSearchHits([])
                setSearchCursor(0)
              }
            }}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault()
                void runSearch(searchQuery)
              } else if (e.key === 'Escape') {
                closeSearch()
              }
            }}
          />
          <Button
            size="sm"
            variant="secondary"
            disabled={searching || searchQuery.trim().length < 2}
            onClick={() => void runSearch(searchQuery)}
          >
            {searching ? tr('检索中…') : tr('查找')}
          </Button>
          {searchHits.length > 0 ? (
            <>
              <span className={s.searchCount}>{trf('{0}/{1}', [searchCursor + 1, searchHits.length])}</span>
              <button type="button" className={s.btn} aria-label={tr('上一处')} onClick={() => stepSearch(-1)}>
                <ChevronLeft size={14} aria-hidden />
              </button>
              <button type="button" className={s.btn} aria-label={tr('下一处')} onClick={() => stepSearch(1)}>
                <ChevronRight size={14} aria-hidden />
              </button>
              <span className={s.hint} title={searchHits[searchCursor]?.snippet}>
                {searchHits[searchCursor]?.snippet}
              </span>
            </>
          ) : (
            searchQuery.trim().length >= 2 && !searching && <span className={s.hint}>{tr('没有找到')}</span>
          )}
          <button type="button" className={s.btn} aria-label={tr('关闭检索')} onClick={closeSearch}>
            <X size={14} aria-hidden />
          </button>
        </div>
      )}

      <div className={s.stage} ref={stageRef} onMouseUp={reportSelection}>
        <div
          className={s.cropViewport}
          data-cropped={activeCrop ? 'true' : undefined}
          style={activeCrop ? { width: frameSize.w, height: frameSize.h } : undefined}
        >
        <div
          className={s.pageFrame}
          style={activeCrop ? {
            transform: `scale(${1 / activeCrop[2]}) translate(${-activeCrop[0] * 100}%, ${-activeCrop[1] * 100}%)`,
            transformOrigin: '0 0',
          } : undefined}
        >
          <canvas ref={canvasRef} className={s.canvas} />
          <div ref={textLayerRef} className={s.textLayer} data-pdf-text-layer="true" />
          <div ref={marksLayerRef} className={s.marksLayer} aria-hidden />
          {/* 扫描版教材首页常常是白页，加上弱网，纯白画布会被当成“加载失败”。
              渲染期间给一层明确的进度遮罩，白页不再等于坏掉。 */}
          {rendering && (
            <div className={s.loadingOverlay}>{trf('正在加载第 {0} 页…', [page])}</div>
          )}
        </div>
        </div>
      </div>
    </div>
  )
}
