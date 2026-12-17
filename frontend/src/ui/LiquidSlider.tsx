import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react'
import { cx } from './controls'
import { useLiquidGlassFilter } from './LiquidGlass'
import s from './liquidSlider.module.css'

export interface LiquidSliderStop<T extends string | number = string> {
  value: T
  label: string
}

export interface LiquidSliderProps {
  value: number
  min?: number
  max?: number
  step?: number
  stops?: Array<{ label: string }>
  onValueChange: (v: number) => void
  /** Optional preview callback during drag before final release commit. */
  onPreviewChange?: (v: number | null) => void
  /** Called continuously during drag with the 0..1 visual intensity fraction, and with null on release. */
  onDragIntensityChange?: (intensity: number | null) => void
  /** Defer calling onValueChange until pointer release (defaults to true for discrete stops). */
  commitOnRelease?: boolean
  /** Enable thermal intensity aura (glow + embers scaling with drag position from 0..1). */
  heatEffect?: boolean
  ariaLabel?: string
  disabled?: boolean
  className?: string
}

const KNOB_W = 38
const KNOB_HALF = KNOB_W / 2
const OFF_TRACK_Y_TOLERANCE = 48

export function LiquidSlider({
  value,
  min = 0,
  max = 100,
  step = 1,
  stops,
  onValueChange,
  onPreviewChange,
  onDragIntensityChange,
  commitOnRelease,
  heatEffect = false,
  ariaLabel,
  disabled,
  className,
}: LiquidSliderProps) {
  const effectiveMin = stops ? 0 : min
  const effectiveMax = stops ? Math.max(0, stops.length - 1) : max
  const effectiveStep = stops ? 1 : step
  const deferCommit = commitOnRelease ?? Boolean(stops && stops.length > 0)

  const trackRef = useRef<HTMLDivElement | null>(null)
  const [trackWidth, setTrackWidth] = useState(0)
  const [pressed, setPressed] = useState(false)
  const [dragFraction, setDragFraction] = useState<number | null>(null)

  const activePointerIdRef = useRef<number | null>(null)
  const originValueRef = useRef<number>(value)
  const grabOffsetRef = useRef<number>(0)
  const lastPreviewValRef = useRef<number>(value)
  const dragCanceledRef = useRef(false)
  const rafRef = useRef<number | null>(null)
  const pendingClientXRef = useRef<number | null>(null)
  const cleanupRef = useRef<(() => void) | null>(null)

  const { backdropFilter, svgFilter } = useLiquidGlassFilter(56, 36, 18, {
    frost: 0.45,
    dispersion: 0.18,
    depth: 11,
  })

  useLayoutEffect(() => {
    const el = trackRef.current
    if (!el) return
    const measure = () => setTrackWidth(el.clientWidth || el.getBoundingClientRect().width)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => () => {
    cleanupRef.current?.()
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current)
  }, [])

  const span = Math.max(effectiveMax - effectiveMin, 1e-6)
  const committedFraction = Math.max(0, Math.min(1, (value - effectiveMin) / span))
  const visualFraction = dragFraction !== null ? dragFraction : committedFraction

  const fractionFromClientX = useCallback((clientX: number, grabOffset = 0) => {
    const el = trackRef.current
    if (!el) return 0
    const rect = el.getBoundingClientRect()
    const usable = Math.max(1, rect.width - KNOB_W)
    return Math.max(0, Math.min(1, (clientX - grabOffset - rect.left - KNOB_HALF) / usable))
  }, [])

  const snapValue = useCallback(
    (frac: number) => {
      const raw = effectiveMin + frac * span
      const snapped = Math.round((raw - effectiveMin) / effectiveStep) * effectiveStep + effectiveMin
      return Math.max(effectiveMin, Math.min(effectiveMax, Number(snapped.toFixed(6))))
    },
    [effectiveMin, effectiveMax, effectiveStep, span],
  )

  const finishDrag = useCallback(
    (commit: boolean, finalClientX?: number) => {
      cleanupRef.current?.()
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current)
        rafRef.current = null
      }
      pendingClientXRef.current = null
      activePointerIdRef.current = null

      setPressed(false)
      setDragFraction(null)
      onDragIntensityChange?.(null)
      onPreviewChange?.(null)

      if (commit && !dragCanceledRef.current) {
        const finalFrac =
          finalClientX !== undefined
            ? fractionFromClientX(finalClientX, grabOffsetRef.current)
            : (lastPreviewValRef.current - effectiveMin) / span
        const next = snapValue(finalFrac)
        if (next !== originValueRef.current) {
          onValueChange(next)
        }
      } else if (!deferCommit && lastPreviewValRef.current !== originValueRef.current) {
        // Continuous sliders roll back cleanly to the pre-drag committed value on cancel/Esc.
        onValueChange(originValueRef.current)
      }
    },
    [deferCommit, effectiveMin, fractionFromClientX, onDragIntensityChange, onPreviewChange, onValueChange, snapValue, span],
  )

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (disabled || e.button !== 0 || !e.isPrimary || activePointerIdRef.current !== null) return
    const el = e.currentTarget
    const rect = el.getBoundingClientRect()
    const usable = Math.max(1, rect.width - KNOB_W)
    const knobCenterX = rect.left + KNOB_HALF + committedFraction * usable
    const hitKnob = Math.abs(e.clientX - knobCenterX) <= KNOB_HALF + 8

    e.preventDefault()
    el.focus({ preventScroll: true })
    try {
      el.setPointerCapture(e.pointerId)
    } catch {
      // Ignore synthetic PointerEvents without capture support.
    }

    activePointerIdRef.current = e.pointerId
    originValueRef.current = value
    lastPreviewValRef.current = value
    dragCanceledRef.current = false
    grabOffsetRef.current = hitKnob ? e.clientX - knobCenterX : 0

    const frac = hitKnob ? committedFraction : fractionFromClientX(e.clientX, 0)
    setPressed(true)
    setDragFraction(frac)
    onDragIntensityChange?.(frac)

    const preview = snapValue(frac)
    lastPreviewValRef.current = preview
    onPreviewChange?.(preview)
    if (!deferCommit && preview !== value) {
      onValueChange(preview)
    }

    const onKeyCapture = (ev: globalThis.KeyboardEvent) => {
      if (ev.key !== 'Escape') return
      ev.preventDefault()
      ev.stopPropagation()
      dragCanceledRef.current = true
      finishDrag(false)
    }
    const onWindowBlur = () => {
      dragCanceledRef.current = true
      finishDrag(false)
    }

    window.addEventListener('keydown', onKeyCapture, true)
    window.addEventListener('blur', onWindowBlur)
    cleanupRef.current = () => {
      window.removeEventListener('keydown', onKeyCapture, true)
      window.removeEventListener('blur', onWindowBlur)
      cleanupRef.current = null
    }
  }

  const applyMove = useCallback(
    (clientX: number) => {
      const frac = fractionFromClientX(clientX, grabOffsetRef.current)
      setDragFraction(frac)
      onDragIntensityChange?.(frac)
      const preview = snapValue(frac)
      if (preview !== lastPreviewValRef.current) {
        lastPreviewValRef.current = preview
        onPreviewChange?.(preview)
        if (!deferCommit) {
          onValueChange(preview)
        }
      }
    },
    [deferCommit, fractionFromClientX, onDragIntensityChange, onPreviewChange, onValueChange, snapValue],
  )

  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (disabled || activePointerIdRef.current !== e.pointerId) return
    const rect = e.currentTarget.getBoundingClientRect()
    const centerY = rect.top + rect.height / 2
    if (Math.abs(e.clientY - centerY) > OFF_TRACK_Y_TOLERANCE) {
      // Off-track preview retreat: revert visual preview without committing until pointer returns or cancels.
      setDragFraction(committedFraction)
      onDragIntensityChange?.(committedFraction)
      onPreviewChange?.(originValueRef.current)
      dragCanceledRef.current = true
      return
    }
    dragCanceledRef.current = false
    pendingClientXRef.current = e.clientX
    if (rafRef.current === null) {
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = null
        const nextX = pendingClientXRef.current
        if (nextX !== null && activePointerIdRef.current !== null && !dragCanceledRef.current) {
          applyMove(nextX)
        }
      })
    }
  }

  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (activePointerIdRef.current !== e.pointerId) return
    const rect = e.currentTarget.getBoundingClientRect()
    const centerY = rect.top + rect.height / 2
    const insideY = Math.abs(e.clientY - centerY) <= OFF_TRACK_Y_TOLERANCE
    finishDrag(insideY && !dragCanceledRef.current, e.clientX)
  }

  const onPointerCancel = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (activePointerIdRef.current !== e.pointerId) return
    dragCanceledRef.current = true
    finishDrag(false)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return
    let next: number | null = null
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = Math.min(effectiveMax, value + effectiveStep)
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = Math.max(effectiveMin, value - effectiveStep)
    else if (e.key === 'Home') next = effectiveMin
    else if (e.key === 'End') next = effectiveMax
    if (next !== null) {
      e.preventDefault()
      if (next !== value) onValueChange(next)
    }
  }

  const usablePx = Math.max(0, trackWidth - KNOB_W)
  const knobCenterPx = KNOB_HALF + usablePx * visualFraction
  const usePxTransform = trackWidth > 0
  const fillScale = trackWidth > 0 ? Math.max(0, Math.min(1, knobCenterPx / trackWidth)) : visualFraction

  // Smooth non-linear heat curve: quiet at low, warm at med/high, blazing at xhigh/max.
  const heat = heatEffect ? Math.pow(visualFraction, 1.35) : 0
  const heatLevel = !heatEffect
    ? undefined
    : visualFraction >= 0.92
      ? 'max'
      : visualFraction >= 0.65
        ? 'xhigh'
        : visualFraction >= 0.4
          ? 'high'
          : 'calm'

  const wrapStyle = heatEffect
    ? ({
        '--ls-heat': heat.toFixed(3),
        '--ls-frac': visualFraction.toFixed(3),
      } as CSSProperties)
    : undefined

  const knobLeftFallback = `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${visualFraction})`
  const knobStyle: CSSProperties = usePxTransform
    ? {
        transform: `translate3d(${knobCenterPx.toFixed(2)}px, -50%, 0) translateX(-50%)`,
        ...(pressed
          ? {
              backdropFilter,
              WebkitBackdropFilter: backdropFilter,
            }
          : {}),
      }
    : {
        left: knobLeftFallback,
        transform: 'translate(-50%, -50%)',
        ...(pressed
          ? {
              backdropFilter,
              WebkitBackdropFilter: backdropFilter,
            }
          : {}),
      }

  const activeStopIndex = Math.round(snapValue(visualFraction))

  return (
    <div
      className={cx(s.wrap, className)}
      data-heat={heatLevel}
      data-dragging={pressed || undefined}
      style={wrapStyle}
    >
      {svgFilter}
      <div
        ref={trackRef}
        role="slider"
        tabIndex={disabled ? -1 : 0}
        aria-label={ariaLabel}
        aria-valuemin={effectiveMin}
        aria-valuemax={effectiveMax}
        aria-valuenow={value}
        aria-valuetext={stops?.[Math.round(value)]?.label}
        aria-disabled={disabled || undefined}
        data-disabled={disabled || undefined}
        className={s.sl}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        onLostPointerCapture={onPointerCancel}
        onKeyDown={onKeyDown}
      >
        <span className={s.track} />
        <span
          className={s.fill}
          style={
            usePxTransform
              ? { width: '100%', transform: `scaleX(${fillScale.toFixed(4)})` }
              : { width: knobLeftFallback }
          }
        />
        {stops &&
          stops.map((st, idx) => {
            const frac = stops.length > 1 ? idx / (stops.length - 1) : 0
            return (
              <span
                key={st.label}
                className={s.tick}
                data-on={frac <= visualFraction + 0.001 || undefined}
                data-committed={Math.round(value) === idx || undefined}
                style={{ left: `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${frac})` }}
              />
            )
          })}
        {heatEffect && (
          <span
            className={s.flameAura}
            style={
              usePxTransform
                ? { transform: `translate3d(${knobCenterPx.toFixed(2)}px, -56%, 0) translateX(-50%) scale(calc(0.42 + var(--ls-heat, 0) * 0.88))` }
                : { left: knobLeftFallback }
            }
            aria-hidden="true"
          >
            <span className={s.flameCore} />
            <span className={s.flameTongueA} />
            <span className={s.flameTongueB} />
            <span className={s.flameSparkA} />
            <span className={s.flameSparkB} />
            <span className={s.flameSparkC} />
          </span>
        )}
        <span className={s.knob} data-pressed={pressed || undefined} style={knobStyle} />
      </div>
      {stops && stops.length > 0 && (
        <div className={s.labels}>
          {stops.map((st, idx) => {
            const frac = stops.length > 1 ? idx / (stops.length - 1) : 0
            const active = activeStopIndex === idx
            return (
              <button
                key={st.label}
                type="button"
                className={s.labelBtn}
                disabled={disabled}
                data-on={active || undefined}
                data-first={idx === 0 || undefined}
                data-last={idx === stops.length - 1 || undefined}
                style={{ left: `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${frac})` }}
                onClick={() => {
                  if (idx !== value) onValueChange(idx)
                }}
              >
                {st.label}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
