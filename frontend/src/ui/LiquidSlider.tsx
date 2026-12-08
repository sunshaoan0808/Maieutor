import { useCallback, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react'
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
  /** Called continuously during drag with the 0..1 visual intensity fraction, and with null on release. */
  onDragIntensityChange?: (intensity: number | null) => void
  /** Enable thermal intensity aura (glow + embers scaling with drag position from 0..1). */
  heatEffect?: boolean
  ariaLabel?: string
  disabled?: boolean
  className?: string
}

const KNOB_W = 38
const KNOB_HALF = KNOB_W / 2

export function LiquidSlider({
  value,
  min = 0,
  max = 100,
  step = 1,
  stops,
  onValueChange,
  onDragIntensityChange,
  heatEffect = false,
  ariaLabel,
  disabled,
  className,
}: LiquidSliderProps) {
  const effectiveMin = stops ? 0 : min
  const effectiveMax = stops ? Math.max(0, stops.length - 1) : max
  const effectiveStep = stops ? 1 : step

  const trackRef = useRef<HTMLDivElement | null>(null)
  const [pressed, setPressed] = useState(false)
  const [dragFraction, setDragFraction] = useState<number | null>(null)

  const { backdropFilter, svgFilter } = useLiquidGlassFilter(56, 36, 18, {
    frost: 0.45,
    dispersion: 0.18,
    depth: 11,
  })

  const span = Math.max(effectiveMax - effectiveMin, 1e-6)
  const committedFraction = Math.max(0, Math.min(1, (value - effectiveMin) / span))
  const visualFraction = dragFraction !== null ? dragFraction : committedFraction

  const fractionFromClientX = useCallback((clientX: number) => {
    const el = trackRef.current
    if (!el) return 0
    const rect = el.getBoundingClientRect()
    const usable = Math.max(1, rect.width - KNOB_W)
    return Math.max(0, Math.min(1, (clientX - rect.left - KNOB_HALF) / usable))
  }, [])

  const snapValue = useCallback(
    (frac: number) => {
      const raw = effectiveMin + frac * span
      const snapped = Math.round((raw - effectiveMin) / effectiveStep) * effectiveStep + effectiveMin
      return Math.max(effectiveMin, Math.min(effectiveMax, Number(snapped.toFixed(6))))
    },
    [effectiveMin, effectiveMax, effectiveStep, span],
  )

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (disabled) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    setPressed(true)
    const frac = fractionFromClientX(e.clientX)
    setDragFraction(frac)
    onDragIntensityChange?.(frac)
    const next = snapValue(frac)
    if (next !== value) onValueChange(next)
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!pressed || disabled) return
    const frac = fractionFromClientX(e.clientX)
    setDragFraction(frac)
    onDragIntensityChange?.(frac)
    const next = snapValue(frac)
    if (next !== value) onValueChange(next)
  }

  const endDrag = () => {
    if (!pressed) return
    setPressed(false)
    setDragFraction(null)
    onDragIntensityChange?.(null)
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

  const knobLeft = `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${visualFraction})`
  const fillWidth = `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${visualFraction})`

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

  const knobStyle: CSSProperties = {
    left: knobLeft,
    transform: 'translate(-50%, -50%)',
    ...(pressed
      ? {
          backdropFilter,
          WebkitBackdropFilter: backdropFilter,
        }
      : {}),
  }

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
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onKeyDown={onKeyDown}
      >
        <span className={s.track} />
        <span className={s.fill} style={{ width: fillWidth }} />
        {stops &&
          stops.map((st, idx) => {
            const frac = stops.length > 1 ? idx / (stops.length - 1) : 0
            return (
              <span
                key={st.label}
                className={s.tick}
                data-on={frac <= visualFraction + 0.001 || undefined}
                style={{ left: `calc(${KNOB_HALF}px + (100% - ${KNOB_W}px) * ${frac})` }}
              />
            )
          })}
        {heatEffect && (
          <span
            className={s.flameAura}
            style={{ left: knobLeft }}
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
            const active = Math.round(value) === idx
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
                onClick={() => onValueChange(idx)}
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
