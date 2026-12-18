import { useEffect, useState } from 'react'
import { ExternalLink, Minus, Plus, RotateCcw, X } from 'lucide-react'
import { createPortal } from 'react-dom'
import { skipTimedMotion } from './motion'
import s from './imageLightbox.module.css'

export interface ImageLightboxProps {
  open: boolean
  src: string
  alt?: string
  caption?: string
  materialId?: number | null
  onOpenMaterial?: (materialId: number) => void
  onClose: () => void
}

const MIN_ZOOM = 0.5
const MAX_ZOOM = 4
const ZOOM_STEP = 0.25
const EXIT_MS = 130

export function ImageLightbox({
  open,
  src,
  alt,
  caption,
  materialId,
  onOpenMaterial,
  onClose,
}: ImageLightboxProps) {
  const [rendered, setRendered] = useState(open)
  const [closing, setClosing] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number } | null>(null)

  useEffect(() => {
    if (open) {
      setRendered(true)
      setClosing(false)
      return
    }
    if (!rendered) return
    if (skipTimedMotion()) {
      setRendered(false)
      setClosing(false)
      return
    }
    setClosing(true)
    const timer = window.setTimeout(() => {
      setRendered(false)
      setClosing(false)
    }, EXIT_MS)
    return () => window.clearTimeout(timer)
  }, [open, rendered])

  useEffect(() => {
    if (!open) return
    setZoom(1)
    setNaturalSize(null)
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      } else if (event.key === '+' || event.key === '=') {
        event.preventDefault()
        setZoom(z => Math.min(MAX_ZOOM, Number((z + ZOOM_STEP).toFixed(2))))
      } else if (event.key === '-') {
        event.preventDefault()
        setZoom(z => Math.max(MIN_ZOOM, Number((z - ZOOM_STEP).toFixed(2))))
      } else if (event.key === '0') {
        event.preventDefault()
        setZoom(1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!rendered || !src || typeof document === 'undefined') return null

  const label = caption || alt || '原图预览'

  return createPortal(
    <div
      className={s.backdrop}
      data-state={closing ? 'closed' : 'open'}
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onClick={onClose}
    >
      <div className={s.toolbar} onClick={e => e.stopPropagation()}>
        <div className={s.titleGroup}>
          <span className={s.title}>{label}</span>
          {naturalSize && (
            <span className={s.meta}>
              {naturalSize.w} × {naturalSize.h}
            </span>
          )}
        </div>
        <div className={s.actions}>
          <button
            type="button"
            className={s.toolBtn}
            aria-label="缩小"
            onClick={() => setZoom(z => Math.max(MIN_ZOOM, Number((z - ZOOM_STEP).toFixed(2))))}
            disabled={zoom <= MIN_ZOOM}
          >
            <Minus size={15} />
          </button>
          <span className={s.zoomLabel}>{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            className={s.toolBtn}
            aria-label="放大"
            onClick={() => setZoom(z => Math.min(MAX_ZOOM, Number((z + ZOOM_STEP).toFixed(2))))}
            disabled={zoom >= MAX_ZOOM}
          >
            <Plus size={15} />
          </button>
          <button
            type="button"
            className={s.toolBtn}
            aria-label="重置缩放"
            onClick={() => setZoom(1)}
            disabled={zoom === 1}
          >
            <RotateCcw size={14} />
          </button>
          <a
            href={src}
            target="_blank"
            rel="noreferrer noopener"
            className={s.sourceBtn}
            title="在新标签页打开原图文件"
          >
            <ExternalLink size={14} />
            <span>新标签页</span>
          </a>
          {materialId != null && onOpenMaterial && (
            <button
              type="button"
              className={s.sourceBtn}
              onClick={() => {
                onClose()
                onOpenMaterial(materialId)
              }}
            >
              <ExternalLink size={14} />
              <span>查看原资料</span>
            </button>
          )}
          <button
            type="button"
            className={s.toolBtn}
            aria-label="关闭原图预览"
            onClick={onClose}
          >
            <X size={16} />
          </button>
        </div>
      </div>

      <div
        className={s.stage}
        onClick={e => {
          if (e.target === e.currentTarget) onClose()
        }}
        onWheel={e => {
          if (!e.ctrlKey && !e.metaKey) return
          e.preventDefault()
          const delta = e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP
          setZoom(z => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Number((z + delta).toFixed(2)))))
        }}
      >
        <img
          src={src}
          alt={alt ?? ''}
          className={s.image}
          style={{
            transform: `scale(${zoom})`,
            cursor: zoom > 1 ? 'zoom-out' : 'zoom-in',
          }}
          onLoad={e => {
            const el = e.currentTarget
            if (el.naturalWidth > 0 && el.naturalHeight > 0) {
              setNaturalSize({ w: el.naturalWidth, h: el.naturalHeight })
            }
          }}
          role="button"
          tabIndex={0}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              e.stopPropagation()
              setZoom(z => (z === 1 ? 1.75 : 1))
            }
          }}
          onClick={e => {
            e.stopPropagation()
            setZoom(z => (z === 1 ? 1.75 : 1))
          }}
        />
      </div>
    </div>,
    document.body,
  )
}
