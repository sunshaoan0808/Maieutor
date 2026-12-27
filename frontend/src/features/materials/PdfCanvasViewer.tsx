import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, FileText, Loader2, Maximize2, Minimize2, Sparkles, ZoomIn, ZoomOut } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { materialFileUrl } from '../../services/materialApi'
import { captureApiSession } from '../../services/sessionScope'
import { Button } from '../../ui'
import { ReadingRuler } from './ReadingRuler'
import s from './pdfViewer.module.css'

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
  onAskCurrentPage?: (payload: { blob: Blob; page: number; totalPages: number }) => void | Promise<void>
  /** Let the material reader embed a clean max-height scrollable preview box; side panels keep 100% height. */
  embedded?: boolean
}

type PdfModule = typeof import('pdfjs-dist')
type PdfDocumentProxy = Awaited<ReturnType<PdfModule['getDocument']>['promise']>

let pdfjsPromise: Promise<PdfModule> | null = null
async function loadPdfjs(): Promise<PdfModule> {
  if (!pdfjsPromise) {
    pdfjsPromise = import('pdfjs-dist').then(mod => {
      const worker = new URL(
        'pdfjs-dist/build/pdf.worker.min.mjs',
        import.meta.url,
      )
      // Older public deployments cached the same fingerprint as octet-stream for a year.
      worker.searchParams.set('mime', 'js')
      mod.GlobalWorkerOptions.workerSrc = worker.href
      return mod
    })
  }
  return pdfjsPromise
}

interface PdfPageSlotProps {
  doc: PdfDocumentProxy
  materialId: number
  pageNum: number
  numPages: number
  scale: number
  stageWidth: number
  shouldRender: boolean
  defaultWidth: number
  defaultHeight: number
  onRegisterFrame: (pageNum: number, el: HTMLDivElement | null) => void
  onRegisterCanvas: (pageNum: number, el: HTMLCanvasElement | null) => void
  onSelection?: (text: string, page: number) => void
  onRenderingChange?: (pageNum: number, busy: boolean) => void
  onMeasureBase?: (width: number, height: number) => void
}

function PdfPageSlot({
  doc,
  materialId,
  pageNum,
  numPages,
  scale,
  stageWidth,
  shouldRender,
  defaultWidth,
  defaultHeight,
  onRegisterFrame,
  onRegisterCanvas,
  onSelection,
  onRenderingChange,
  onMeasureBase,
}: PdfPageSlotProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const textLayerRef = useRef<HTMLDivElement | null>(null)
  const renderSettledRef = useRef<Promise<void>>(Promise.resolve())
  const [pageSize, setPageSize] = useState<{ w: number; h: number } | null>(null)

  const setCanvasNode = useCallback((el: HTMLCanvasElement | null) => {
    canvasRef.current = el
    onRegisterCanvas(pageNum, el)
  }, [onRegisterCanvas, pageNum])

  const setFrameNode = useCallback((el: HTMLDivElement | null) => {
    onRegisterFrame(pageNum, el)
  }, [onRegisterFrame, pageNum])

  useEffect(() => {
    if (!shouldRender || stageWidth <= 32 || !canvasRef.current || !textLayerRef.current) return
    let cancelled = false
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null
    let textLayerCancel: (() => void) | null = null

    onRenderingChange?.(pageNum, true)

    const previousRender = renderSettledRef.current
    const work = doc.getPage(pageNum).then(async pdfPage => {
      // Cancellation is asynchronous in pdf.js. Do not reuse the canvas until
      // the preceding render has actually settled.
      await previousRender
      if (cancelled || !canvasRef.current || !textLayerRef.current) return
      const pdfjs = await loadPdfjs()
      if (cancelled || !canvasRef.current || !textLayerRef.current) return

      const baseViewport = pdfPage.getViewport({ scale: 1 })
      if (pageNum === 1 && baseViewport.width > 0 && baseViewport.height > 0) {
        onMeasureBase?.(baseViewport.width, baseViewport.height)
      }
      const fitScale = Math.max(0.25, (stageWidth - 32) / baseViewport.width)
      const effectiveScale = Math.min(3, fitScale * scale)
      const viewport = pdfPage.getViewport({ scale: effectiveScale })

      const cssW = Math.floor(viewport.width)
      const cssH = Math.floor(viewport.height)
      setPageSize(prev => (prev && prev.w === cssW && prev.h === cssH ? prev : { w: cssW, h: cssH }))

      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const canvas = canvasRef.current
      canvas.width = Math.floor(viewport.width * dpr)
      canvas.height = Math.floor(viewport.height * dpr)
      canvas.style.width = `${cssW}px`
      canvas.style.height = `${cssH}px`

      const ctx = canvas.getContext('2d')
      if (!ctx) return
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

      renderTask = pdfPage.render({ canvasContext: ctx, viewport })
      await renderTask.promise
      if (cancelled || !textLayerRef.current) return

      const layerEl = textLayerRef.current
      layerEl.innerHTML = ''
      layerEl.style.width = `${cssW}px`
      layerEl.style.height = `${cssH}px`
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
    }).catch(() => {
      // Cancelled page switch or transient render abort
    }).finally(() => {
      onRenderingChange?.(pageNum, false)
    })
    renderSettledRef.current = work

    return () => {
      cancelled = true
      try { renderTask?.cancel() } catch { /* ignore */ }
      try { textLayerCancel?.() } catch { /* ignore */ }
    }
  }, [doc, materialId, pageNum, scale, stageWidth, shouldRender, onMeasureBase, onRenderingChange])

  const reportSelection = () => {
    if (!onSelection || !textLayerRef.current) return
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return
    const anchor = sel.anchorNode
    if (!anchor || !textLayerRef.current.contains(anchor)) return
    const picked = sel.toString().replace(/\s+/g, ' ').trim()
    if (picked.length >= 2) onSelection(picked.slice(0, 1200), pageNum)
  }

  const slotW = pageSize?.w ?? defaultWidth
  const slotH = pageSize?.h ?? defaultHeight

  return (
    <div
      ref={setFrameNode}
      className={s.pageFrame}
      data-page={pageNum}
      style={slotW > 0 && slotH > 0 ? { width: `${slotW}px`, minHeight: `${slotH}px` } : undefined}
      onMouseUp={reportSelection}
    >
      {shouldRender ? (
        <>
          <canvas ref={setCanvasNode} className={s.canvas} />
          <div ref={textLayerRef} className={s.textLayer} />
        </>
      ) : (
        <div className={s.pagePlaceholder} aria-hidden>
          <span>{trf('第 {0} 页', [pageNum])}</span>
        </div>
      )}
      {numPages > 1 && (
        <span className={s.pageBadge} aria-hidden>
          {pageNum} / {numPages}
        </span>
      )}
    </div>
  )
}

export function PdfCanvasViewer({
  materialId,
  sourceUrl,
  autoFallbackOn404 = false,
  targetPage,
  targetPageKey,
  onPageChange,
  onFallbackText,
  onSelection,
  onAskCurrentPage,
  embedded = false,
}: PdfViewerProps) {
  const [doc, setDoc] = useState<PdfDocumentProxy | null>(null)
  const [numPages, setNumPages] = useState(0)
  const [page, setPage] = useState(1)
  const [pageInput, setPageInput] = useState('1')
  const [scale, setScale] = useState(1.0)
  const [fullscreen, setFullscreen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [renderingPages, setRenderingPages] = useState<Set<number>>(() => new Set())
  const [nearPages, setNearPages] = useState<Set<number>>(() => new Set())
  const [capturing, setCapturing] = useState(false)
  const [error, setError] = useState('')
  const [stageWidth, setStageWidth] = useState(0)
  const [baseAspect, setBaseAspect] = useState(1.414) // A4 fallback until page 1 measures

  const stageRef = useRef<HTMLDivElement | null>(null)
  const docMaterialRef = useRef<number | null>(null)
  const pageFrameMapRef = useRef<Map<number, HTMLDivElement>>(new Map())
  const canvasMapRef = useRef<Map<number, HTMLCanvasElement>>(new Map())
  const programmaticScrollUntilRef = useRef(0)
  const activePageRef = useRef(1)
  activePageRef.current = page

  const registerFrame = useCallback((pageNum: number, el: HTMLDivElement | null) => {
    if (el) pageFrameMapRef.current.set(pageNum, el)
    else pageFrameMapRef.current.delete(pageNum)
  }, [])

  const registerCanvas = useCallback((pageNum: number, el: HTMLCanvasElement | null) => {
    if (el) canvasMapRef.current.set(pageNum, el)
    else canvasMapRef.current.delete(pageNum)
  }, [])

  const handleMeasureBase = useCallback((w: number, h: number) => {
    if (w > 0 && h > 0) {
      const ratio = h / w
      setBaseAspect(prev => (Math.abs(prev - ratio) > 0.01 ? ratio : prev))
    }
  }, [])

  const handleRenderingChange = useCallback((pageNum: number, busy: boolean) => {
    setRenderingPages(prev => {
      const has = prev.has(pageNum)
      if (busy === has) return prev
      const next = new Set(prev)
      if (busy) next.add(pageNum)
      else next.delete(pageNum)
      return next
    })
  }, [])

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
    setPage(1)
    setPageInput('1')
    setNumPages(0)
    setScale(1.0)
    setFullscreen(false)
    setStageWidth(0)
    setRenderingPages(new Set())
    setNearPages(new Set())
    pageFrameMapRef.current.clear()
    canvasMapRef.current.clear()

    const headers: Record<string, string> = {}
    if (session.userId !== null) headers['X-Mnemox-User-Id'] = String(session.userId)

    void fetch(sourceUrl || materialFileUrl(materialId), {
      credentials: 'include',
      headers,
      signal: abort.signal,
    })
      .then(async res => {
        if (!res.ok) {
          if (res.status === 404 && autoFallbackOn404 && onFallbackText) {
            if (active && !abort.signal.aborted) onFallbackText()
            return
          }
          throw new Error(res.status === 404 ? tr('未找到原版排版文件') : tr('加载原版文件失败'))
        }
        const bytes = await res.arrayBuffer()
        if (!active || abort.signal.aborted) return
        const pdfjs = await loadPdfjs()
        if (!active || abort.signal.aborted) return
        loadingTask = pdfjs.getDocument({ data: bytes })
        const nextDoc = await loadingTask.promise
        if (!active || abort.signal.aborted) {
          void nextDoc.destroy?.()
          return
        }
        loadedDoc = nextDoc
        docMaterialRef.current = materialId
        setDoc(nextDoc)
        setNumPages(nextDoc.numPages)
        const initialPage = targetPage && targetPage >= 1 && targetPage <= nextDoc.numPages ? targetPage : 1
        setPage(initialPage)
        setPageInput(String(initialPage))
        setLoading(false)
      })
      .catch(err => {
        if (!active || abort.signal.aborted) return
        setError(err instanceof Error ? err.message : tr('无法渲染 PDF 原件'))
        setLoading(false)
      })

    return () => {
      active = false
      session.signal.removeEventListener('abort', onSessionAbort)
      abort.abort()
      docMaterialRef.current = null
      if (loadingTask) void loadingTask.destroy?.()
      if (loadedDoc) void loadedDoc.destroy?.()
    }
  }, [materialId, sourceUrl])

  const scrollToPage = useCallback((nextPage: number, behavior: ScrollBehavior = 'smooth') => {
    const stage = stageRef.current
    const frame = pageFrameMapRef.current.get(nextPage)
    if (!stage || !frame) return
    programmaticScrollUntilRef.current = Date.now() + (behavior === 'smooth' ? 500 : 150)
    const top = Math.max(0, frame.offsetTop - 12)
    if (typeof stage.scrollTo === 'function') {
      stage.scrollTo({ top, behavior })
    } else {
      stage.scrollTop = top
    }
  }, [])

  useEffect(() => {
    if (!targetPage || !numPages) return
    const clamped = Math.max(1, Math.min(numPages, Math.floor(targetPage)))
    setPage(clamped)
    setPageInput(String(clamped))
    const timer = window.setTimeout(() => scrollToPage(clamped, 'auto'), 40)
    return () => window.clearTimeout(timer)
  }, [targetPage, targetPageKey, numPages, scrollToPage])

  useEffect(() => {
    if (!doc || docMaterialRef.current !== materialId || numPages <= 0) return
    onPageChange?.(page, numPages)
  }, [doc, materialId, page, numPages, onPageChange])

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
  }, [loading, error, materialId, fullscreen])

  // Track pages near the scrollable stage viewport for eager continuous-scroll rendering
  useEffect(() => {
    const stage = stageRef.current
    if (!stage || !doc || numPages <= 1 || typeof IntersectionObserver === 'undefined') return
    const visible = new Set<number>()
    const observer = new IntersectionObserver(
      entries => {
        let changed = false
        for (const entry of entries) {
          const p = Number((entry.target as HTMLElement).dataset.page)
          if (!Number.isFinite(p)) continue
          if (entry.isIntersecting) {
            if (!visible.has(p)) {
              visible.add(p)
              changed = true
            }
          } else if (visible.delete(p)) {
            changed = true
          }
        }
        if (changed) setNearPages(new Set(visible))
      },
      { root: stage, rootMargin: '420px 0px', threshold: 0.01 },
    )
    pageFrameMapRef.current.forEach(el => observer.observe(el))
    return () => observer.disconnect()
  }, [doc, numPages, materialId, stageWidth, fullscreen])

  // Smooth scroll-spy: sync active page number in toolbar as user scrolls vertically
  useEffect(() => {
    const stage = stageRef.current
    if (!stage || !doc || numPages <= 1) return
    let rafId = 0
    const syncActivePageFromScroll = () => {
      rafId = 0
      if (Date.now() < programmaticScrollUntilRef.current) return
      const focusY = stage.scrollTop + stage.clientHeight * 0.35
      let bestPage = activePageRef.current
      let bestDist = Number.POSITIVE_INFINITY
      pageFrameMapRef.current.forEach((el, pNum) => {
        const top = el.offsetTop
        const bottom = top + el.offsetHeight
        if (focusY >= top && focusY <= bottom) {
          bestPage = pNum
          bestDist = 0
          return
        }
        const center = top + el.offsetHeight / 2
        const dist = Math.abs(center - focusY)
        if (dist < bestDist) {
          bestDist = dist
          bestPage = pNum
        }
      })
      if (bestPage !== activePageRef.current) {
        setPage(bestPage)
        setPageInput(String(bestPage))
      }
    }
    const onScroll = () => {
      if (!rafId) rafId = window.requestAnimationFrame(syncActivePageFromScroll)
    }
    stage.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      stage.removeEventListener('scroll', onScroll)
      if (rafId) window.cancelAnimationFrame(rafId)
    }
  }, [doc, numPages, materialId])

  useEffect(() => {
    if (!fullscreen) return
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') setFullscreen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [fullscreen])

  const goTo = (nextPage: number) => {
    if (!numPages) return
    const clamped = Math.max(1, Math.min(numPages, Math.floor(nextPage)))
    setPage(clamped)
    setPageInput(String(clamped))
    scrollToPage(clamped, 'smooth')
  }

  const handleAskCurrentPage = async () => {
    const canvas = canvasMapRef.current.get(page)
    if (!onAskCurrentPage || capturing || loading || renderingPages.has(page) || !canvas) return
    setCapturing(true)
    try {
      const blob = await new Promise<Blob | null>(resolve => {
        if (typeof canvas.toBlob === 'function') {
          canvas.toBlob(resolve, 'image/jpeg', 0.88)
        } else {
          resolve(null)
        }
      })
      if (blob) await onAskCurrentPage({ blob, page, totalPages: numPages || page })
    } finally {
      setCapturing(false)
    }
  }

  const pageNumbers = useMemo(
    () => Array.from({ length: numPages }, (_, idx) => idx + 1),
    [numPages],
  )

  const defaultSlotWidth = stageWidth > 32 ? Math.floor((stageWidth - 32) * scale) : 0
  const defaultSlotHeight = defaultSlotWidth > 0 ? Math.floor(defaultSlotWidth * baseAspect) : 0
  const rendering = renderingPages.has(page)

  if (loading) {
    return (
      <div className={s.state}>
        <Loader2 size={18} className={s.spin} aria-hidden />
        <span>{tr('正在载入原版排版…')}</span>
      </div>
    )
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

  return (
    <>
      {fullscreen && <div className={s.fullscreenBackdrop} onClick={() => setFullscreen(false)} aria-hidden />}
      <div
        className={s.wrap}
        data-embedded={(embedded && !fullscreen) || undefined}
        data-fullscreen={fullscreen || undefined}
        data-multipage={(numPages > 1) || undefined}
      >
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
                onFocus={e => e.currentTarget.select()}
                onKeyDown={e => {
                  if (e.nativeEvent.isComposing) return
                  if (e.key === 'Escape') {
                    e.preventDefault()
                    e.currentTarget.blur()
                  } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
                    e.preventDefault()
                    goTo(page + (e.key === 'ArrowUp' ? 1 : -1))
                  }
                }}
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
              title={tr('重置为适合宽度')}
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
            <button
              type="button"
              className={s.btn}
              aria-label={fullscreen ? tr('退出全屏') : tr('全屏阅读')}
              title={fullscreen ? tr('退出全屏 (Esc)') : tr('全屏阅读')}
              onClick={() => setFullscreen(v => !v)}
            >
              {fullscreen ? <Minimize2 size={13} aria-hidden /> : <Maximize2 size={13} aria-hidden />}
            </button>
          </div>

          <ReadingRuler key={materialId} page={page} pages={numPages} goTo={goTo} />
          <div className={s.barEnd}>
            {rendering && <span className={s.hint}>{trf('第 {0} 页渲染中…', [page])}</span>}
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
          </div>
        </div>

        <div className={s.stage} ref={stageRef}>
          {doc && pageNumbers.map(pNum => {
            const withinActive = pNum === page || (nearPages.has(pNum) && Math.abs(pNum - page) <= 4)
            return (
              <PdfPageSlot
                key={`${materialId}-${pNum}`}
                doc={doc}
                materialId={materialId}
                pageNum={pNum}
                numPages={numPages}
                scale={scale}
                stageWidth={stageWidth}
                shouldRender={withinActive}
                defaultWidth={defaultSlotWidth}
                defaultHeight={defaultSlotHeight}
                onRegisterFrame={registerFrame}
                onRegisterCanvas={registerCanvas}
                onSelection={onSelection}
                onRenderingChange={handleRenderingChange}
                onMeasureBase={handleMeasureBase}
              />
            )
          })}
        </div>
      </div>
    </>
  )
}
