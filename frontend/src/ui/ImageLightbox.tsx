import { useEffect, useRef, useState } from 'react'
import { Check, ChevronLeft, ExternalLink, Minus, Plus, RotateCcw, X } from 'lucide-react'
import { createPortal } from 'react-dom'
import s from './imageLightbox.module.css'
import { toast } from './toast'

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

/** 复制文本：navigator.clipboard 在安卓 WebView 里常常没有权限或被静默拒绝，
 *  所以退到 textarea + execCommand('copy')，这条老路在 WebView 里反而更稳。 */
function copyText(text: string): boolean {
  try {
    if (navigator.clipboard?.writeText) {
      // 不 await：execCommand 回退要在同一个用户手势内同步完成
      navigator.clipboard.writeText(text).catch(() => {})
    }
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '-1000px'
    ta.style.opacity = '0'
    document.body.append(ta)
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand?.('copy') ?? false
    ta.remove()
    return ok
  } catch {
    return false
  }
}

export function ImageLightbox({
  open,
  src,
  alt,
  caption,
  materialId,
  onOpenMaterial,
  onClose,
}: ImageLightboxProps) {
  const [zoom, setZoom] = useState(1)
  const [copied, setCopied] = useState<'' | 'ok' | 'manual'>('')
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number } | null>(null)
  const pinchRef = useRef<{ startDist: number; startZoom: number } | null>(null)
  // 单指拖动/原生滚动后浏览器仍可能补一个 click，会把灯箱直接关掉（现象：一拖就没了）。
  // 记一下位移，拖动超过 10px 就吃掉紧随其后的 click。
  const tapRef = useRef<{ x: number; y: number; sl: number; st: number; moved: boolean } | null>(null)
  const suppressClickUntil = useRef(0)

  const clampZoom = (z: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Number(z.toFixed(2))))

  // 手机 WebView 关掉了页面级缩放（`setSupportZoom(false)`），双指捏合必须自己实现，
  // 否则用户在灯箱里怎么捏都没反应——图片等于「不能缩放」。用 touch 事件而不是 pointer：
  // 双指时浏览器会把 pointer 流 cancel 掉，touch 才能拿到稳定的两点坐标。
  const onTouchStart = (event: React.TouchEvent<HTMLDivElement>) => {
    if (event.touches.length === 1) {
      const el = event.currentTarget
      tapRef.current = {
        x: event.touches[0].clientX,
        y: event.touches[0].clientY,
        sl: el.scrollLeft,
        st: el.scrollTop,
        moved: false,
      }
      return
    }
    if (event.touches.length !== 2) return
    event.preventDefault()
    const [a, b] = [event.touches[0], event.touches[1]]
    pinchRef.current = { startDist: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1, startZoom: zoom }
  }

  const onTouchMove = (event: React.TouchEvent<HTMLDivElement>) => {
    const tap = tapRef.current
    if (tap && event.touches.length === 1) {
      const dx = event.touches[0].clientX - tap.x
      const dy = event.touches[0].clientY - tap.y
      if (Math.hypot(dx, dy) > 10) tap.moved = true
      // 放大后自己搬 scrollLeft/Top 做平移：WebView 里 touch-action + 原生滚动的组合
      // 经常被外壳吞掉（用户表现就是「捏大了拖不动」），手动搬最稳。
      if (zoom > 1) {
        const el = event.currentTarget
        el.scrollLeft = tap.sl - dx
        el.scrollTop = tap.st - dy
      }
      return
    }
    const pinch = pinchRef.current
    if (!pinch || event.touches.length !== 2) return
    event.preventDefault()
    const [a, b] = [event.touches[0], event.touches[1]]
    const dist = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)
    if (dist > 0) setZoom(clampZoom(pinch.startZoom * (dist / pinch.startDist)))
  }

  const onTouchEnd = (event: React.TouchEvent<HTMLDivElement>) => {
    if (event.touches.length < 2) pinchRef.current = null
    if (tapRef.current) {
      if (tapRef.current.moved) suppressClickUntil.current = Date.now() + 500
      tapRef.current = null
    }
  }

  const clickSuppressed = () => Date.now() < suppressClickUntil.current

  // 手机端没有 Esc：开灯箱时压一条 history，让「左滑/返回键」只关灯箱，而不是把整篇阅读一起退掉。
  // 用 X / 点背景关闭时把这条 history 主动 pop 掉，避免用户下次返回多退一层。
  useEffect(() => {
    if (!open) return
    window.history.pushState({ ...(window.history.state || {}), imageLightbox: true }, '')
    let closedByHistory = false
    const onPopState = () => {
      closedByHistory = true
      onClose()
    }
    window.addEventListener('popstate', onPopState)
    return () => {
      window.removeEventListener('popstate', onPopState)
      if (!closedByHistory && window.history.state?.imageLightbox) {
        window.history.back()
      }
    }
  }, [open, onClose])

  useEffect(() => {
    if (!open) return
    setZoom(1)
    setCopied('')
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

  if (!open || !src || typeof document === 'undefined') return null

  const label = caption || alt || '原图预览'

  return createPortal(
    <div
      className={s.backdrop}
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onClick={onClose}
    >
      <div className={s.toolbar} onClick={e => e.stopPropagation()}>
        <button
          type="button"
          className={s.backBtn}
          aria-label="返回阅读"
          onClick={onClose}
        >
          <ChevronLeft size={16} />
          <span>返回阅读</span>
        </button>
        <div className={s.titleGroup}>
          <span className={s.title}>{label}</span>
          {naturalSize && (
            <span className={s.meta}>
              {naturalSize.w} × {naturalSize.h}
            </span>
          )}
        </div>
        <div className={s.actions}>
          <div className={s.zoomGroup}>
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
          </div>
          <button
            type="button"
            className={copied ? `${s.sourceBtn} ${s.sourceBtnDone}` : s.sourceBtn}
            title="复制原图链接（手机壳里打开新标签页会黑屏，这里改成复制链接）"
            aria-label="复制原图链接"
            onClick={() => {
              const link = new URL(src, window.location.origin).href
              // WebView 里 navigator.clipboard 常常静默失败，先试 execCommand，再回退到手动选择。
              const ok = copyText(link)
              setCopied(ok ? 'ok' : 'manual')
              if (ok) window.setTimeout(() => setCopied(''), 2400)
              toast.success(ok ? '图片链接已复制' : '复制失败，请长按下面的链接手动复制', {
                description: ok ? '粘贴到浏览器或聊天窗口即可打开原图' : link,
                duration: ok ? 2200 : 6000,
              })
            }}
          >
            {copied === 'ok' ? <Check size={14} /> : <ExternalLink size={14} />}
            <span className={s.btnText}>{copied === 'ok' ? '已复制' : '复制链接'}</span>
          </button>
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
              <span className={s.btnText}>查看原资料</span>
            </button>
          )}
          <button
            type="button"
            className={s.closeBtn}
            aria-label="关闭原图预览"
            onClick={onClose}
          >
            <X size={16} />
          </button>
        </div>
      </div>

      <div
        className={zoom > 1 ? `${s.stage} ${s.stageZoomed}` : s.stage}
        onTouchStart={onTouchStart}
        onTouchMove={onTouchMove}
        onTouchEnd={onTouchEnd}
        onTouchCancel={onTouchEnd}
        onClick={e => {
          // 必须 stopPropagation：否则事件冒泡到 backdrop 的 onClick 直接关掉灯箱
          //（这就是「拖一下就没了」的真凶）。
          e.stopPropagation()
          if (clickSuppressed()) return
          if (e.target === e.currentTarget) onClose()
        }}
        onWheel={e => {
          if (!e.ctrlKey && !e.metaKey) return
          e.preventDefault()
          const delta = e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP
          setZoom(z => clampZoom(z + delta))
        }}
      >
        <img
          src={src}
          alt={alt ?? ''}
          className={s.image}
          style={{
            width: `${Math.round(zoom * 100)}%`,
            maxWidth: zoom === 1 ? '100%' : 'none',
            maxHeight: 'none',
            height: 'auto',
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
            if (clickSuppressed()) return
            setZoom(z => (z === 1 ? 1.75 : 1))
          }}
        />
      </div>

      {/* 底部常驻返回：拇指够得到，也避开 Android 状态栏与手势条 */}
      <div className={s.bottomBar} onClick={e => e.stopPropagation()}>
        {copied === 'manual' ? (
          <input
            className={s.linkInput}
            aria-label="原图链接"
            readOnly
            value={new URL(src, window.location.origin).href}
            onFocus={e => e.currentTarget.select()}
            onClick={e => e.currentTarget.select()}
          />
        ) : null}
        {copied === 'ok' ? <span className={s.copiedToast}>链接已复制</span> : null}
        <div className={s.bottomRow}>
          <button type="button" className={s.bottomClose} aria-label="关闭原图预览" onClick={onClose}>
            <X size={15} />
            <span>关闭</span>
          </button>
          <span className={s.bottomHint}>
            {copied === 'manual' ? '长按链接手动复制' : `双指捏合缩放 · ${Math.round(zoom * 100)}%`}
          </span>
        </div>
      </div>
    </div>,
    document.body,
  )
}
