import { useEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { getLocale } from '../../i18n'
import s from './focus.module.css'

export type FocusInstrumentKind = 'dial' | 'hourglass'

export const MAX_FOCUS_MINUTES = 180

interface FocusInstrumentProps {
  kind: FocusInstrumentKind
  shownSeconds: number
  minutes: number
  progress: number
  active: boolean
  isRunning: boolean
  isPaused: boolean
  isBreak: boolean
  taskTitle: string
  onDialMinutesChange: (minutes: number) => void
}

const DIAL_SIZE = 248
const DIAL_CENTER = DIAL_SIZE / 2
const DIAL_ARC_R = 98
const DIAL_INNER_ARC_R = 90
const DIAL_CIRC = 2 * Math.PI * DIAL_ARC_R
const DIAL_INNER_CIRC = 2 * Math.PI * DIAL_INNER_ARC_R

function formatClock(seconds: number) {
  const safe = Math.max(0, Math.floor(seconds))
  const m = Math.floor(safe / 60)
  const sec = safe % 60
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
}

function formatDurationLabel(minutes: number, en: boolean) {
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h === 0) return en ? `${minutes} min` : `${minutes} 分钟`
  if (m === 0) return en ? `${h}h` : `${h} 小时`
  return en ? `${h}h ${m}m` : `${h} 小时 ${m} 分`
}

export function FocusInstrument({
  kind,
  shownSeconds,
  minutes,
  progress,
  active,
  isRunning,
  isPaused,
  isBreak,
  taskTitle,
  onDialMinutesChange,
}: FocusInstrumentProps) {
  const en = getLocale() === 'en-US'
  const dialRef = useRef<SVGSVGElement | null>(null)
  const dragRef = useRef<{ lastDeg: number; exactMinutes: number } | null>(null)
  const [dragging, setDragging] = useState(false)
  const [flipping, setFlipping] = useState(false)
  const prevRunningRef = useRef(isRunning)

  useEffect(() => {
    if (kind === 'hourglass' && isRunning && !prevRunningRef.current) {
      setFlipping(true)
      const timer = window.setTimeout(() => setFlipping(false), 740)
      prevRunningRef.current = isRunning
      return () => window.clearTimeout(timer)
    }
    prevRunningRef.current = isRunning
    return undefined
  }, [isRunning, kind])

  const ticks = useMemo(() => {
    return Array.from({ length: 60 }, (_, i) => {
      const angle = ((i * 6 - 90) * Math.PI) / 180
      const major = i % 5 === 0
      const cardinal = i % 15 === 0
      const r1 = cardinal ? 102 : major ? 104 : 107
      const r2 = 112
      return {
        i,
        major,
        cardinal,
        x1: DIAL_CENTER + Math.cos(angle) * r1,
        y1: DIAL_CENTER + Math.sin(angle) * r1,
        x2: DIAL_CENTER + Math.cos(angle) * r2,
        y2: DIAL_CENTER + Math.sin(angle) * r2,
      }
    })
  }, [])

  const clampedProgress = Math.max(0, Math.min(1, progress))
  const lap = Math.floor(Math.max(0, minutes - 1) / 60) + 1 // 1 (1-60), 2 (61-120), 3 (121-180)
  const lapMinutes = minutes === 0 ? 0 : ((minutes - 1) % 60) + 1
  const dialRatio = active
    ? Math.max(0, Math.min(1, 1 - clampedProgress))
    : Math.max(1 / 60, Math.min(1, lapMinutes / 60))

  const knobAngleRad = ((dialRatio * 360 - 90) * Math.PI) / 180
  const knobX = DIAL_CENTER + Math.cos(knobAngleRad) * DIAL_ARC_R
  const knobY = DIAL_CENTER + Math.sin(knobAngleRad) * DIAL_ARC_R

  const pointerAngleDeg = (clientX: number, clientY: number): number | null => {
    const svg = dialRef.current
    if (!svg) return null
    const rect = svg.getBoundingClientRect()
    if (!rect.width || !rect.height) return null
    const cx = rect.left + rect.width / 2
    const cy = rect.top + rect.height / 2
    let deg = (Math.atan2(clientY - cy, clientX - cx) * 180) / Math.PI + 90
    if (deg < 0) deg += 360
    return deg
  }

  const handlePointerDown = (event: PointerEvent<SVGSVGElement>) => {
    if (active) return
    if (event.pointerType === 'mouse' && event.button !== 0) return
    const deg = pointerAngleDeg(event.clientX, event.clientY)
    if (deg === null) return
    setDragging(true)
    if (typeof event.currentTarget.setPointerCapture === 'function') {
      event.currentTarget.setPointerCapture(event.pointerId)
    }
    const currentBaseLap = Math.floor(Math.max(0, minutes - 1) / 60)
    const clickedInLap = Math.max(1, Math.min(60, Math.round(deg / 6) || 60))
    const initialMinutes = Math.max(1, Math.min(MAX_FOCUS_MINUTES, currentBaseLap * 60 + clickedInLap))
    dragRef.current = { lastDeg: deg, exactMinutes: initialMinutes }
    if (initialMinutes !== minutes) onDialMinutesChange(initialMinutes)
  }

  const handlePointerMove = (event: PointerEvent<SVGSVGElement>) => {
    if (!dragging || active || !dragRef.current) return
    const deg = pointerAngleDeg(event.clientX, event.clientY)
    if (deg === null) return
    const prevDeg = dragRef.current.lastDeg
    let deltaDeg = deg - prevDeg
    if (deltaDeg > 180) deltaDeg -= 360
    if (deltaDeg < -180) deltaDeg += 360
    dragRef.current.lastDeg = deg
    const nextExact = Math.max(1, Math.min(MAX_FOCUS_MINUTES, dragRef.current.exactMinutes + deltaDeg / 6))
    dragRef.current.exactMinutes = nextExact
    const rounded = Math.max(1, Math.min(MAX_FOCUS_MINUTES, Math.round(nextExact)))
    if (rounded !== minutes) onDialMinutesChange(rounded)
  }

  const handlePointerUp = (event: PointerEvent<SVGSVGElement>) => {
    if (!dragging) return
    setDragging(false)
    dragRef.current = null
    if (
      typeof event.currentTarget.hasPointerCapture === 'function' &&
      event.currentTarget.hasPointerCapture(event.pointerId)
    ) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const modeLabel = isBreak
    ? en ? 'Break' : '休息中'
    : isPaused
      ? en ? 'Paused' : '已暂停'
      : isRunning
        ? en ? 'In flow' : '专注中'
        : en ? 'Ready' : '准备开始'

  const formatted = formatClock(shownSeconds)

  if (kind === 'hourglass') {
    const sandProgress = active ? clampedProgress : 0.16
    const topSandY = 28 + sandProgress * 78
    const moundPeakY = 194 - sandProgress * 56

    return (
      <div className={s.hourglassWrap} data-running={isRunning || undefined} data-break={isBreak || undefined}>
        <svg
          viewBox="0 0 180 220"
          className={`${s.hourglassSvg} ${flipping ? s.hourglassFlipped : ''}`}
          aria-hidden="true"
        >
          <defs>
            <clipPath id="mx-hg-top-bulb">
              <path d="M40 24 H140 C140 72 104 98 93 108 H87 C76 98 40 72 40 24 Z" />
            </clipPath>
            <clipPath id="mx-hg-bot-bulb">
              <path d="M87 112 H93 C104 122 140 148 140 196 H40 C40 148 76 122 87 112 Z" />
            </clipPath>
          </defs>
          <rect x="28" y="14" width="124" height="8" rx="4" className={s.hgCap} />
          <rect x="28" y="198" width="124" height="8" rx="4" className={s.hgCap} />
          <path
            d="M40 22 H140 C140 72 102 100 92 110 C102 120 140 148 140 198 H40 C40 148 78 120 88 110 C78 100 40 72 40 22 Z"
            className={s.hgGlass}
          />
          <rect
            x="34"
            y={topSandY}
            width="112"
            height="86"
            className={s.hgTopSand}
            clipPath="url(#mx-hg-top-bulb)"
          />
          <line
            x1="90"
            y1="108"
            x2="90"
            y2="194"
            className={s.hgStream}
            data-flowing={isRunning || undefined}
          />
          <path
            d={`M36 196 Q90 ${moundPeakY.toFixed(1)} 144 196 Z`}
            className={s.hgBotSand}
            clipPath="url(#mx-hg-bot-bulb)"
          />
          <path
            d="M52 32 C54 62 72 86 82 98"
            className={s.hgSheen}
          />
        </svg>
        <div className={s.clock} role="timer" aria-live="off" aria-label={en ? `Remaining ${formatted}` : `剩余 ${formatted}`}>
          <span className={s.time}>{formatted}</span>
          <span className={s.mode}>
            <i className={s.modeDot} />
            {modeLabel}
          </span>
        </div>
      </div>
    )
  }

  return (
    <div
      className={s.dialWrap}
      data-interactive={!active || undefined}
      data-dragging={dragging || undefined}
      data-running={isRunning || undefined}
      data-break={isBreak || undefined}
      data-lap={lap}
    >
      <svg
        ref={dialRef}
        viewBox={`0 0 ${DIAL_SIZE} ${DIAL_SIZE}`}
        className={s.dialSvg}
        data-dial-svg="true"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        aria-hidden="true"
      >
        <defs>
          <radialGradient id="mx-dial-ink-wash" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="var(--ring-color, var(--mx-live))" stopOpacity="0.16" />
            <stop offset="58%" stopColor="var(--mx-ink)" stopOpacity="0.06" />
            <stop offset="100%" stopColor="var(--ring-color, var(--mx-live))" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle cx={DIAL_CENTER} cy={DIAL_CENTER} r="88" fill="url(#mx-dial-ink-wash)" className={s.dialBloom} />
        <circle cx={DIAL_CENTER} cy={DIAL_CENTER} r="112" className={s.dialOuterRim} />
        <g className={s.dialTicksGroup}>
          {ticks.map(t => (
            <line
              key={t.i}
              x1={t.x1}
              y1={t.y1}
              x2={t.x2}
              y2={t.y2}
              className={t.cardinal ? s.dialTickCardinal : t.major ? s.dialTickMajor : s.dialTickMinor}
            />
          ))}
        </g>
        <circle cx={DIAL_CENTER} cy={DIAL_CENTER} r={DIAL_ARC_R} className={s.ringTrack} />
        {!active && lap >= 2 && (
          <circle
            cx={DIAL_CENTER}
            cy={DIAL_CENTER}
            r={DIAL_INNER_ARC_R}
            className={s.ringLapTrack}
            strokeDasharray={DIAL_INNER_CIRC}
            strokeDashoffset={0}
          />
        )}
        {!active && lap >= 3 && (
          <circle
            cx={DIAL_CENTER}
            cy={DIAL_CENTER}
            r={DIAL_INNER_ARC_R - 6}
            className={s.ringLapTrackSecond}
            strokeDasharray={2 * Math.PI * (DIAL_INNER_ARC_R - 6)}
            strokeDashoffset={0}
          />
        )}
        <circle
          cx={DIAL_CENTER}
          cy={DIAL_CENTER}
          r={DIAL_ARC_R}
          className={s.ringValue}
          transform={`rotate(-90 ${DIAL_CENTER} ${DIAL_CENTER})`}
          strokeDasharray={DIAL_CIRC}
          strokeDashoffset={DIAL_CIRC * (1 - dialRatio)}
        />
        {!active ? (
          <g className={s.dialKnob} transform={`translate(${knobX} ${knobY})`}>
            <g className={s.dialKnobInner}>
              <circle cx="0" cy="0" r="11" className={s.dialKnobHalo} />
              <circle cx="0" cy="0" r="7.5" className={s.dialKnobOuter} />
              <circle cx="0" cy="0" r="3" className={s.dialKnobCore} />
              <circle cx="-2.1" cy="-2.1" r="1.4" className={s.dialKnobSpec} />
            </g>
          </g>
        ) : (
          <g className={s.dialActiveTipGroup} transform={`translate(${knobX} ${knobY})`}>
            {isRunning && <circle cx="0" cy="0" r="9.5" className={s.dialActivePulse} />}
            <circle cx="0" cy="0" r="4.5" className={s.dialActiveTip} />
          </g>
        )}
      </svg>

      <div className={s.clock} role="timer" aria-live="off" aria-label={en ? `Remaining ${formatted}` : `剩余 ${formatted}`}>
        <span className={s.time}>{formatted}</span>
        <span className={s.mode}>
          <i className={s.modeDot} />
          {modeLabel}
          {!active && lap > 1 && (
            <span className={s.lapBadge}>
              {en ? `Lap ${lap}` : `第 ${lap} 圈`}
            </span>
          )}
        </span>
        {!active && (
          <span className={s.dialHint}>
            {dragging || lap > 1
              ? formatDurationLabel(minutes, en)
              : (en ? 'Wind multiple turns (up to 180m)' : '可顺时针多圈旋转 · 最高 180 分')}
          </span>
        )}
        {active && taskTitle && (
          <span className={s.dialActiveTask} title={taskTitle}>{taskTitle}</span>
        )}
      </div>
    </div>
  )
}
