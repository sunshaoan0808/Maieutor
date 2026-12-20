import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { BrandMark } from '../../ui/brand'
import { tr, useLocaleStore } from '../../i18n'
import { useThemeStore } from '../../stores/themeStore'
import {
  buildMaieutorCalligraphy,
  clamp,
  DAWN_WASH_DURATION_MS,
  DAWN_WASH_SWAP_MS,
  renderDawnWashFrame,
  renderMaieutorStroke,
} from './maieutorCalligraphy'
import {
  markWebFolioIntroSeen,
  shouldShowWebFolioIntro,
  subscribeFolioReplay,
} from './folioIntroState'
import s from './folioIntro.module.css'

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
}

export function FolioIntro({ onDone }: { onDone: () => void }) {
  useLocaleStore(st => st.locale)
  const resolvedTheme = useThemeStore(st => st.resolvedTheme)
  const isDark = resolvedTheme === 'dark'

  const inkCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const washCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const ctaRef = useRef<HTMLButtonElement | null>(null)
  const enteringRef = useRef(false)
  const doneRef = useRef(false)
  const settledRef = useRef(prefersReducedMotion())

  const [shown, setShown] = useState(true)
  const [sealShown, setSealShown] = useState(false)
  const [ruleShown, setRuleShown] = useState(false)
  const [copyShown, setCopyShown] = useState(false)
  const [ctaShown] = useState(true)
  const [settled, setSettled] = useState(() => prefersReducedMotion())
  const [melting, setMelting] = useState(false)
  const [faded, setFaded] = useState(false)

  const finish = useCallback(() => {
    if (doneRef.current) return
    doneRef.current = true
    markWebFolioIntroSeen()
    onDone()
  }, [onDone])

  // Draw the continuous 60fps fountain-pen "maieutor" stroke.
  useEffect(() => {
    const canvas = inkCanvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const path = buildMaieutorCalligraphy()
    const reduced = prefersReducedMotion()
    let rafId: number | null = null
    const timers: number[] = []

    const drawAt = (raw: number) => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const rect = canvas.getBoundingClientRect()
      const cw = Math.max(280, Math.round(rect.width || 560))
      const ch = Math.max(100, Math.round(rect.height || 148))
      if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
        canvas.width = Math.round(cw * dpr)
        canvas.height = Math.round(ch * dpr)
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const styles = getComputedStyle(document.documentElement)
      const inkColor = styles.getPropertyValue('--mx-ink').trim() || (isDark ? '#EEEAE2' : '#171614')
      const liveColor = styles.getPropertyValue('--mx-live').trim() || (isDark ? '#E4553A' : '#C8412B')
      renderMaieutorStroke(ctx, path, cw, ch, raw, inkColor, liveColor)
    }

    timers.push(window.setTimeout(() => setShown(true), 24))
    timers.push(window.setTimeout(() => setSealShown(true), 120))
    ctaRef.current?.focus({ preventScroll: true })

    if (reduced) {
      settledRef.current = true
      setSettled(true)
      drawAt(1)
      setRuleShown(true)
      setCopyShown(true)
    } else {
      const t0 = performance.now()
      const dur = 3000
      const tick = (now: number) => {
        if (enteringRef.current) return
        const raw = clamp((now - t0 - 180) / dur)
        drawAt(raw)
        if (raw < 1) {
          rafId = requestAnimationFrame(tick)
        } else {
          settledRef.current = true
          setSettled(true)
        }
      }
      rafId = requestAnimationFrame(tick)
      timers.push(window.setTimeout(() => setRuleShown(true), 1200))
      timers.push(window.setTimeout(() => setCopyShown(true), 1400))
    }

    const onResize = () => {
      if (settledRef.current) drawAt(1)
    }
    window.addEventListener('resize', onResize)

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
      timers.forEach(clearTimeout)
      window.removeEventListener('resize', onResize)
    }
  }, [isDark])

  const triggerEnter = useCallback((instant = false) => {
    if (enteringRef.current) return
    enteringRef.current = true
    markWebFolioIntroSeen()

    const reduced = prefersReducedMotion()
    const washCanvas = washCanvasRef.current
    const ctx = washCanvas?.getContext('2d')

    if (instant || reduced || !washCanvas || !ctx) {
      setFaded(true)
      window.setTimeout(finish, instant ? 180 : 280)
      return
    }

    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    const w = window.innerWidth
    const h = window.innerHeight
    washCanvas.width = Math.round(w * dpr)
    washCanvas.height = Math.round(h * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    const rect = ctaRef.current?.getBoundingClientRect()
    const ox = rect && rect.width > 0 ? rect.left + rect.width / 2 : w * 0.78
    const oy = rect && rect.height > 0 ? rect.top + rect.height / 2 : h * 0.84

    setMelting(true)
    const t0 = performance.now()
    let swapped = false

    const frame = (now: number) => {
      const elapsed = now - t0
      if (elapsed >= DAWN_WASH_SWAP_MS && !swapped) {
        swapped = true
        setFaded(true)
      }
      renderDawnWashFrame(ctx, w, h, ox, oy, elapsed, isDark)
      if (elapsed < DAWN_WASH_DURATION_MS) {
        requestAnimationFrame(frame)
      } else {
        ctx.clearRect(0, 0, w, h)
        finish()
      }
    }
    requestAnimationFrame(frame)
  }, [finish, isDark])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (enteringRef.current) return
      if (e.key === 'Escape') {
        e.preventDefault()
        triggerEnter(true)
      } else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault()
        triggerEnter(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [triggerEnter])

  return (
    <div
      className={s.root}
      data-passthrough={faded || undefined}
      role="dialog"
      aria-modal="true"
      aria-label={tr('欢迎来到启问')}
    >
      <div className={s.cover} data-faded={faded || undefined}>
        <svg className={s.grain} aria-hidden="true">
          <filter id="mxFolioGrain">
            <feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="3" stitchTiles="stitch" />
          </filter>
          <rect width="100%" height="100%" filter="url(#mxFolioGrain)" />
        </svg>

        <div className={s.folio} data-shown={shown || undefined} data-melting={melting || undefined}>
          <div className={s.top}>
            <span>MAIEUTOR</span>
            <span className={s.sealTile} data-shown={sealShown || undefined} aria-hidden="true">
              <BrandMark size={21} spark sparkTone="live" />
            </span>
            <span>{tr('启问 · 循证学习舱')}</span>
          </div>

          <div className={s.mid}>
            <canvas ref={inkCanvasRef} className={s.inkCanvas} aria-label="maieutor" />
            <div className={s.rule} data-shown={ruleShown || undefined} />
            <p className={s.welcome} data-shown={copyShown || undefined}>
              {tr('欢迎来到你的沉静学习舱')}
            </p>
            <p className={s.sub} data-shown={copyShown || undefined}>
              {tr('启问 Maieutor · 让每一份资料与思考，都有迹可循')}
            </p>
          </div>

          <div className={s.bot}>
            <div className={s.status}>
              <span className={s.dot} aria-hidden="true" />
              <span>{tr('学习空间已就绪')}</span>
            </div>
            <button
              ref={ctaRef}
              type="button"
              className={s.cta}
              data-shown={ctaShown || undefined}
              aria-label={tr('翻开第一页或跳过开场动画')}
              onClick={() => triggerEnter(false)}
            >
              {settled ? tr('翻开第一页 →') : `${tr('翻开第一页')} / ${tr('跳过')} →`}
            </button>
          </div>
        </div>
      </div>

      <canvas ref={washCanvasRef} className={s.washCanvas} aria-hidden="true" />
    </div>
  )
}

/** Shows the first-visit folio intro on Web and handles on-demand replays from Settings. */
export function FolioIntroHost({ replayKey: externalReplayKey = 0 }: { replayKey?: number } = {}) {
  const { pathname, search } = useLocation()
  const [open, setOpen] = useState(() => externalReplayKey > 0 || shouldShowWebFolioIntro(pathname, search))
  const [replayKey, setReplayKey] = useState(externalReplayKey)

  useEffect(() => {
    if (externalReplayKey > 0) {
      setReplayKey(externalReplayKey)
      setOpen(true)
    }
  }, [externalReplayKey])

  useEffect(() => {
    return subscribeFolioReplay(() => {
      setReplayKey(k => k + 1)
      setOpen(true)
    })
  }, [])

  if (!open) return null
  return <FolioIntro key={replayKey} onDone={() => setOpen(false)} />
}
